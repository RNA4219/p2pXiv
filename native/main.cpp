#include "catalog.hpp"
#include <iostream>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

int main(int argc, char**) {
    if (argc != 1) return 2;
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    try {
        std::string input(p2pxiv::max_request + 1, '\0');
        std::cin.read(input.data(), static_cast<std::streamsize>(input.size()));
        if (!std::cin.eof() || std::cin.bad()) return 2;
        input.resize(static_cast<std::size_t>(std::cin.gcount()));
        const auto result = p2pxiv::catalog_request(input);
        std::cout << result << '\n';
        return std::cout ? 0 : 2;
    } catch (...) {
        // JSON 解析器や OS の例外メッセージには入力値やパスが含まれる。
        return 1;
    }
}
