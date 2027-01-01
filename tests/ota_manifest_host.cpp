#include "ota_protocol.h"
#include <cassert>
#include <iostream>
#include <string>
int main(int argc, char** argv) {
    const char* target = argc == 2 ? argv[1] : "1.0.5";
    const std::string release = std::string("ayukost-") + target;
    using namespace ayukost_ota;
    std::string raw;
    std::getline(std::cin, raw);
    uint8_t hash[32];
    uint32_t size = 0;
    auto parse = [&](const std::string& in, int pin, const char* version) {
        return parseManifest(in.c_str(), release.c_str(), version, pin, size, hash);
    };
    assert(parse(raw, -1, "1.0.4"));
    assert(!parse(raw, 32, "1.0.4"));
    assert(!parse(raw, -1, target));
    assert(!parse(raw, -1, "1.0.3"));
    assert(!parse(raw + " ", -1, "1.0.4"));
    assert(!parse("{\"schema\":1," + raw.substr(1), -1, "1.0.4"));
    assert(!parse(raw.substr(0, raw.size()-1), -1, "1.0.4"));
    uint32_t parts[3];
    for (const char* v : {"1.02.3", "1.2", "1000000.0.0", "1.2.3a", "1.2.3.4", ""})
        assert(!parseVersion(v, parts));
    std::cout << "PASS signed manifest compatibility and rejection cases\n";
}
