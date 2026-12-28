#include "catalog.hpp"
#include <nlohmann/json.hpp>
#include <zlib.h>

#include <algorithm>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <map>
#include <set>
#include <stdexcept>
#include <string_view>
#include <vector>

namespace p2pxiv {
namespace {
using Json = nlohmann::json;
using std::string;
using std::size_t;
using std::uint32_t;
namespace fs = std::filesystem;

constexpr size_t MiB = 1024 * 1024;
constexpr size_t max_cases = 4000, max_catalog = 2 * MiB;
constexpr const char* fields[] = {"title", "folder", "source_url", "status", "repro_kind", "category"};

void require(bool ok) {
    if (!ok) throw std::invalid_argument("invalid catalog request");
}

string fold(string s) {
    for (char& c : s) if (c >= 'A' && c <= 'Z') c += 'a' - 'A';
    return s;
}

bool printable(const string& value) {
    return std::none_of(value.begin(), value.end(), [](unsigned char c) { return c < 32 || c == 127; });
}

void check_name(const string& name) {
    require(!name.empty() && name.size() <= 1024 && printable(name));
    require(name.find_first_of("\\:*?\"<>|") == string::npos);
    (void)Json(name).dump(); // 不正な UTF-8 を拒否する。
    size_t start = 0;
    for (int part = 0; ; ++part) {
        const auto end = name.find('/', start);
        const string segment = name.substr(start, end - start);
        require(part < 32 && !segment.empty() && segment.back() != '.' && segment.back() != ' ');
        if (end == string::npos) return;
        start = end + 1;
    }
}

Json parse_json(const string& data) {
    require(data.find('\0') == string::npos);
    std::vector<std::set<string>> keys;
    return Json::parse(data, [&](int depth, Json::parse_event_t event, Json& value) {
        require(depth <= 20);
        using Event = Json::parse_event_t;
        if (event == Event::object_start) keys.emplace_back();
        if (event == Event::key) require(keys.back().insert(value.get<string>()).second);
        if (event == Event::object_end) keys.pop_back();
        return true;
    });
}

uint32_t u16(const string& bytes, size_t offset) {
    const auto* p = reinterpret_cast<const unsigned char*>(bytes.data() + offset);
    return p[0] | (uint32_t{p[1]} << 8);
}

uint32_t u32(const string& bytes, size_t offset) {
    return u16(bytes, offset) | (u16(bytes, offset + 2) << 16);
}

uint32_t checksum(const string& bytes) {
    return static_cast<uint32_t>(crc32_z(0, reinterpret_cast<const Bytef*>(bytes.data()), bytes.size()));
}

struct Member {
    string name;
    uint32_t method, crc, packed, size;
    size_t offset;
};

struct Catalog {
    Json cases;
    string commit;
    std::map<string, std::map<string, std::pair<uint32_t, uint32_t>>> files;
};

// HSP が生成する単一ディスクの ZIP32 に限定する。ディレクトリと各ヘッダーを
// 照合し、展開するのはルートの catalog.json だけ。パスをファイル名に使わない。
class Archive {
    std::ifstream input;
    size_t length = 0;

    string read(size_t pos, size_t count) {
        require(pos <= length && count <= length - pos);
        string data(count, '\0');
        input.seekg(static_cast<std::streamoff>(pos));
        input.read(data.data(), static_cast<std::streamsize>(count));
        return data;
    }

    string catalog_bytes(const Member& file) {
        require(file.size > 0 && file.size <= max_catalog && file.packed <= max_catalog + 65536);
        string packed = read(file.offset, file.packed);
        if (file.method == 0) {
            require(checksum(packed) == file.crc);
            return packed;
        }
        string result(file.size + 1, '\0');
        z_stream z{};
        z.next_in = reinterpret_cast<Bytef*>(packed.data());
        z.avail_in = file.packed;
        z.next_out = reinterpret_cast<Bytef*>(result.data());
        z.avail_out = file.size + 1;
        require(inflateInit2(&z, -MAX_WBITS) == Z_OK);
        const int rc = inflate(&z, Z_FINISH);
        inflateEnd(&z);
        require(rc == Z_STREAM_END && z.total_out == file.size && z.total_in == file.packed);
        result.resize(file.size);
        require(checksum(result) == file.crc);
        return result;
    }

public:
    explicit Archive(const string& path) {
        require(!path.empty() && path.size() <= 32768 && printable(path));
        const auto file = fs::u8path(path);
        require(file.is_absolute() && fs::is_regular_file(fs::symlink_status(file)));
        input.exceptions(std::ios::badbit | std::ios::failbit);
        input.open(file, std::ios::binary | std::ios::ate);
        const auto size = input.tellg();
        require(size >= 22 && size <= static_cast<std::streamoff>(64 * MiB));
        length = static_cast<size_t>(size);
    }

    Catalog load() {
        Catalog catalog;
        const size_t tail_len = std::min<size_t>(length, 65535 + 22);
        const string tail = read(length - tail_len, tail_len);
        size_t end = tail.rfind("PK\x05\x06", tail_len - 22);
        require(end != string::npos && end + 22 + u16(tail, end + 20) == tail_len);
        require(u32(tail, end + 4) == 0 && u16(tail, end + 8) == u16(tail, end + 10));
        const size_t count = u16(tail, end + 10);
        const size_t dir_length = u32(tail, end + 12), dir_start = u32(tail, end + 16);
        require(count && count <= 10000 && dir_length <= 8 * MiB);
        require(dir_start <= length && dir_start + dir_length == length - tail_len + end);
        constexpr std::string_view prefix = "https://github.com/King-of-Jimoto/Human-Slop-Papers/tree/";
        const string comment = tail.substr(end + 22);
        if (comment.size() == prefix.size() + 40 && comment.compare(0, prefix.size(), prefix) == 0 &&
            comment.find_first_not_of("0123456789abcdefABCDEF", prefix.size()) == string::npos)
            catalog.commit = fold(comment.substr(prefix.size()));

        const string dir = read(dir_start, dir_length);
        std::set<string> names;
        std::map<size_t, size_t> ranges;
        Member root{};
        size_t p = 0, total = 0;
        for (size_t i = 0; i < count; ++i) {
            require(p + 46 <= dir.size() && u32(dir, p) == 0x02014b50);
            const size_t name_len = u16(dir, p + 28), extra = u16(dir, p + 30), note = u16(dir, p + 32);
            const uint32_t flags = u16(dir, p + 8), method = u16(dir, p + 10);
            // 暗号化・後置データ記述子・ZIP64・代替名を持つ拡張フィールドを許可しない。
            require(name_len && name_len <= 1024 && !extra && !u16(dir, p + 34));
            require(p + 46 + name_len + note <= dir.size());
            require((method == 0 || method == 8) && !(flags & ~(method == 8 ? 0x806u : 0x800u)));
            Member file{dir.substr(p + 46, name_len), method, u32(dir, p + 16),
                        u32(dir, p + 20), u32(dir, p + 24), u32(dir, p + 42)};
            const bool directory = file.name.back() == '/';
            const auto type = (u32(dir, p + 38) >> 16) & 0170000;
            require(type == 0 || type == (directory ? 0040000u : 0100000u));
            require(!directory || (file.size == 0 && file.crc == 0));
            const string name = directory ? file.name.substr(0, name_len - 1) : file.name;
            check_name(name);
            require(names.insert(fold(name)).second);
            require(file.size <= 8 * MiB && (total += file.size) <= 64 * MiB);
            require(method == 0 ? file.size == file.packed :
                    (file.packed != 0 && file.size <= uint64_t{file.packed} * 256));
            const size_t local = file.offset;
            require(local <= dir_start && local + 30 + name_len <= dir_start);
            const string header = read(local, 30 + name_len);
            require(u32(header, 0) == 0x04034b50 && u16(header, 26) == name_len && !u16(header, 28));
            require(header.compare(4, 22, dir, p + 6, 22) == 0 && header.compare(30, name_len, file.name) == 0);
            file.offset += 30 + name_len;
            require(file.packed <= dir_start - file.offset);
            require(ranges.emplace(local, file.offset + file.packed).second);
            if (!directory && name == "catalog.json") root = file;
            const size_t slash = name.find('/');
            if (!directory && slash != string::npos)
                catalog.files[name.substr(0, slash)][name.substr(slash + 1)] = {file.size, file.crc};
            p += 46 + name_len + note;
        }
        require(p == dir_length && root.size != 0);
        size_t next = 0;
        for (const auto& [start, finish] : ranges) {
            require(start == next);
            next = finish;
        }
        require(next == dir_start);
        auto doc = parse_json(catalog_bytes(root));
        require(doc.is_object() && doc.at("schema_version").is_number_integer() && doc.at("schema_version") == 1);
        catalog.cases = std::move(doc.at("cases"));
        require(catalog.cases.is_array() && catalog.cases.size() <= max_cases &&
                doc.at("count").is_number_unsigned() && doc.at("count") == catalog.cases.size());
        std::set<string> folders;
        for (auto& item : catalog.cases) {
            require(item.is_object());
            for (const auto* key : {"status", "category", "repro_kind", "source_url"})
                if (!item.contains(key)) item[key] = "";
            for (const auto* key : fields) {
                const auto& value = item.at(key).get_ref<const string&>();
                require(value.size() <= 2048 && printable(value));
            }
            require(!item.at("title").get_ref<const string&>().empty());
            const auto folder = item.at("folder").get<string>();
            check_name(folder);
            require(folder.size() <= 400 && folder.find('/') == string::npos && folders.insert(fold(folder)).second);
            const auto url = item.at("source_url").get<string>();
            if (!url.empty()) {
                require(url.find_first_of(" \\") == string::npos);
                require(url.rfind("https://", 0) == 0 || url.rfind("http://", 0) == 0);
                const auto host = url.find("://") + 3;
                const auto authority = url.substr(host, url.find_first_of("/?#", host) - host);
                require(!authority.empty() && authority.find('@') == string::npos);
            }
        }
        return catalog;
    }
};

using Manifest = std::map<string, string>;

string hex32(uint32_t n) {
    string out(8, '0');
    for (int i = 7; i >= 0; --i, n >>= 4) out[i] = "0123456789abcdef"[n & 15];
    return out;
}

Manifest manifest(const Catalog& catalog) {
    Manifest result;
    for (const auto& item : catalog.cases) {
        const auto folder = item.at("folder").get<string>();
        // json のオブジェクトとファイル名をキー順にし、ZIP の並び・日時・圧縮方式に依存させない。
        string data = item.dump() + "\n";
        const auto found = catalog.files.find(folder);
        if (found != catalog.files.end()) {
            for (const auto& [path, value] : found->second)
                data += path + '\0' + hex32(value.first) + hex32(value.second) + '\n';
        }
        result.emplace(folder, hex32(checksum(data)));
    }
    return result;
}

Manifest supplied(const Json& input) {
    require(input.is_object() && input.size() <= max_cases);
    Manifest result;
    std::set<string> names;
    for (const auto& [name, value] : input.items()) {
        check_name(name);
        require(name.size() <= 400 && name.find('/') == string::npos && names.insert(fold(name)).second);
        const auto sig = value.get<string>();
        require(sig.size() == 8 && sig.find_first_not_of("0123456789abcdef") == string::npos);
        result.emplace(name, sig);
    }
    return result;
}

Json diff(const Manifest& before, const Manifest& after) {
    Json added = Json::array(), changed = Json::array(), removed = Json::array();
    size_t unchanged = 0;
    for (const auto& [name, hash] : before) {
        const auto next = after.find(name);
        if (next == after.end()) removed.push_back(name);
        else if (hash != next->second) changed.push_back(name);
        else ++unchanged;
    }
    for (const auto& item : after) if (!before.count(item.first)) added.push_back(item.first);
    return {{"added", added}, {"changed", changed}, {"removed", removed}, {"unchanged", unchanged}};
}

Json search(const Catalog& catalog, const Json& request) {
    const auto q = fold(request.value("q", string{}));
    const auto kind = request.value("repro_kind", string{}), status = request.value("status", string{});
    require(q.size() <= 2048 && kind.size() <= 128 && status.size() <= 128);
    auto number = [&](const char* key, size_t fallback, size_t max) {
        if (!request.contains(key)) return fallback;
        const auto& n = request.at(key);
        require(n.is_number_unsigned() && n <= max);
        return n.get<size_t>();
    };
    const auto limit = number("limit", 20, 100), offset = number("offset", 0, 1000000);
    require(limit > 0);
    size_t total = 0;
    Json items = Json::array();
    for (const auto& item : catalog.cases) {
        if ((!kind.empty() && kind != item.at("repro_kind")) || (!status.empty() && status != item.at("status"))) continue;
        if (!q.empty() && std::none_of(std::begin(fields), std::end(fields), [&](const char* key) {
            return fold(item.at(key).get<string>()).find(q) != string::npos;
        })) continue;
        if (total++ < offset || items.size() >= limit) continue;
        Json row = Json::object();
        for (auto key : fields) row[key] = item.at(key);
        items.push_back(std::move(row));
    }
    return {{"total", total}, {"items", items}, {"commit", catalog.commit}};
}
} // namespace

std::string catalog_request(const std::string& request) {
    require(!request.empty() && request.size() <= max_request);
    const Json input = parse_json(request);
    const auto op = input.at("op").get<string>();
    require(op == "search" || op == "diff" || op == "manifest");
    const auto base = Archive(input.at("path").get<string>()).load();
    if (op == "search") return search(base, input).dump();
    if (op == "manifest") return Json{{"manifest", manifest(base)}}.dump();
    require(input.contains("new_manifest") != input.contains("new_path"));
    const auto after = input.contains("new_path")
        ? manifest(Archive(input.at("new_path").get<string>()).load())
        : supplied(input.at("new_manifest"));
    return diff(manifest(base), after).dump();
}
} // namespace p2pxiv
