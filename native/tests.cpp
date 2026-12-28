#include "catalog.hpp"
#include <nlohmann/json.hpp>
#include <zlib.h>

#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
using namespace std;
using Json = nlohmann::json;

void check(bool condition) {
    if (!condition) throw runtime_error("unexpected result");
}

string le(uint32_t n, int width = 2) {
    string bytes;
    while (width--) {
        bytes.push_back(static_cast<char>(n & 255));
        n >>= 8;
    }
    return bytes;
}

struct File {
    string name, data;
    uint32_t flags = 0x800, method = 0, type = 0100644;
};

// 固定した小さな ZIP32 を組み、異常系ではヘッダーの各値だけを変える。
string archive(const vector<File>& files, const string& comment = {}) {
    string out, directory;
    for (const auto& f : files) {
        const auto size = static_cast<uint32_t>(f.data.size());
        const auto crc = crc32_z(0, reinterpret_cast<const Bytef*>(f.data.data()), size);
        const auto data = f.method == 8 ? "\x01" + le(size) + le(~size) + f.data : f.data;
        const auto fields = le(20) + le(f.flags) + le(f.method) + le(0, 4) + le(crc, 4) +
                            le(data.size(), 4) + le(size, 4) + le(f.name.size()) + le(0);
        directory += "PK\x01\x02" + le(0x314) + fields + le(0, 6) + le(f.type << 16, 4) +
                     le(out.size(), 4) + f.name;
        out += "PK\x03\x04" + fields + f.name + data;
    }
    return out + directory + "PK\x05\x06" + le(0, 4) + le(files.size()) + le(files.size()) +
           le(directory.size(), 4) + le(out.size(), 4) + le(comment.size()) + comment;
}

Json row(string name) {
    return {{"title", "Paper " + name}, {"folder", name}, {"source_url", "https://example.org/p"},
            {"category", "math"}, {"repro_kind", "stdlib"}, {"status", "unreported"},
            {"pinned_ref", "r1"}};
}
string document(Json rows) {
    return Json{{"schema_version", 1}, {"count", rows.size()}, {"cases", rows}}.dump();
}

Json run(const Json& request) {
    return Json::parse(p2pxiv::catalog_request(request.dump()));
}
void reject(const string& request) {
    try {
        p2pxiv::catalog_request(request);
    } catch (const exception&) {
        return;
    }
    throw runtime_error("accepted malformed input");
}

void tests() {
    const auto root = filesystem::current_path();
    auto write = [&](const string& name, const string& zip) {
        const auto path = root / filesystem::u8path(name);
        ofstream output(path, ios::binary);
        output.exceptions(ios::failbit | ios::badbit);
        output << zip;
        output.close();
        return path.u8string();
    };
    auto one = row("日本語"), two = row("Two"), three = row("Three"), four = row("Four");
    two["status"] = "upstream-fixed";
    const string sha(40, 'a');
    const string comment = "https://github.com/King-of-Jimoto/Human-Slop-Papers/tree/" + sha;
    const auto doc = document({one, two, three, four});
    const auto blob = archive({{"catalog.json", doc, 0x800, 8}, {"日本語/output.txt", "abc"},
                               {"Three/sub/file.py", "kept"}}, comment);
    const auto first = write("catalog-検証.zip", blob);
    Json search = {{"op", "search"}, {"path", first}, {"q", "pApEr 日本"}};
    const Json found = run(search);
    check(found.at("total") == 1 && found.at("commit") == sha);
    check(found.at("items")[0].at("folder") == "日本語" && found.at("items")[0].size() == 6);
    search.update({{"q", ""}, {"limit", 1}, {"offset", 1}, {"repro_kind", "stdlib"}});
    check(run(search)["total"] == 4 && run(search)["items"][0]["folder"] == "Two");
    search["status"] = "unreported";
    check(run(search)["total"] == 3 && run(search)["items"][0]["folder"] == "Three");
    search["offset"] = 100;
    check(run(search)["items"].empty());
    for (auto n : {-1, 0, 101}) {
        search["limit"] = n;
        reject(search.dump());
    }

    two["pinned_ref"] = "r2";
    const auto second = write("new.zip", archive({{"Three/sub/file.py", "kept", 0x800, 8},
        {"catalog.json", document({two, one, three, row("New")})}, {"日本語/output.txt", "xyz"}}, "not a commit"));
    check(run({{"op", "search"}, {"path", second}})["commit"] == "");
    const Json signature = run({{"op", "manifest"}, {"path", second}}).at("manifest");
    check(signature.size() == 4 && signature["日本語"].get<string>().size() == 8);
    Json diff = {{"op", "diff"}, {"path", first}, {"new_path", second}};
    auto expected = run(diff);
    check(expected == Json{{"added", {"New"}}, {"removed", {"Four"}},
                           {"changed", {"Two", "日本語"}}, {"unchanged", 1}});
    diff["new_manifest"] = signature;
    reject(diff.dump());
    diff.erase("new_path");
    check(run(diff) == expected);
    diff["new_manifest"] = {{"../bad", "aaaaaaaa"}};
    reject(diff.dump());

    auto bad = [&](const string& bytes) {
        reject(Json{{"op", "search"}, {"path", write("bad.zip", bytes)}}.dump());
    };
    const File root_file{"catalog.json", doc};
    Json minimal = {{"title", "Unclassified"}, {"folder", "Pending"}};
    Json blank = minimal;
    for (const auto* key : {"status", "category", "repro_kind", "source_url"}) blank[key] = "";
    for (const auto& item : {minimal, blank}) {
        const auto path = write("pending.zip", archive({{"catalog.json", document({item})}}));
        check(run({{"op", "search"}, {"path", path}})["items"][0] == blank);
        check(run({{"op", "search"}, {"path", path}, {"status", "done"}})["total"] == 0);
    }
    for (const auto* key : {"title", "folder", "status", "category", "repro_kind", "source_url"}) {
        auto invalid = blank;
        invalid[key] = 3;
        bad(archive({{"catalog.json", document({invalid})}}));
    }
    for (const auto* key : {"title", "folder"}) {
        auto invalid = minimal;
        invalid[key] = "";
        bad(archive({{"catalog.json", document({invalid})}}));
        invalid.erase(key);
        bad(archive({{"catalog.json", document({invalid})}}));
    }
    for (const auto* url : {"javascript:alert(1)", "https://", "https://name@site.example"}) {
        auto invalid = minimal;
        invalid["source_url"] = url;
        bad(archive({{"catalog.json", document({invalid})}}));
    }
    bad(archive({{"other/catalog.json", doc}}));
    bad(archive({root_file, root_file}));
    bad(archive({root_file, {"CATALOG.json", doc}}));
    bad(archive({root_file, {"case/p.py", "x"}, {"case/p.py", "y"}}));
    bad(archive({root_file, {"../bad", "x"}}));
    bad(archive({root_file, {"other", "", 1}}));
    bad(archive({{"catalog.json", doc, 0, 12}}));
    bad(archive({root_file, {"link", "x", 0, 0, 0120777}}));
    bad(archive({{"catalog.json", document({one, one})}}));
    bad(archive({{"catalog.json", R"({"schema_version":1,"count":0,"count":1,"cases":[]})"}}));
    bad(archive({{"catalog.json", R"({"schema_version":1,"count":1,"cases":[]})"}}));
    bad(archive({{"catalog.json", string(2 * 1024 * 1024 + 1, ' ')}}));
    bad(blob.substr(0, blob.size() - 1));
    bad(blob + "unexpected");
    auto corrupt = blob;
    corrupt.at(30) ^= 1; // ローカル名が中央の名前と異なる。
    bad(corrupt);
    corrupt = blob;
    corrupt.at(50) ^= 1; // 圧縮データの CRC 不一致。
    bad(corrupt);
    corrupt = blob;
    corrupt.replace(corrupt.find("PK\x01\x02") + 24, 4, le(0xffffffff, 4));
    bad(corrupt);
    reject(Json{{"op", "search"}, {"path", "bad.zip"}}.dump());
    reject(string(p2pxiv::max_request + 1, ' '));
    reject(string(99, '[') + string(99, ']'));
    reject(R"({"op":"search","op":"diff"})");
}
} // namespace

int main() {
    try {
        tests();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "catalog test failed: " << e.what() << '\n';
        return 1;
    }
}
