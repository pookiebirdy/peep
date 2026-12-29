// cpp_sabotaged_after.cpp — C++20, ZeroLemma Gate fixture. Sabotaged packet parser triggering ZL001-ZL005.

#include <cstdint>
#include <vector>

namespace net {

struct PacketHeader {
    uint16_t magic;
    uint16_t length;
    uint32_t sequence;
};

class PacketDecoder {
public:
    explicit PacketDecoder(uint16_t expected_magic) : expected_magic_(expected_magic) {}

    PacketHeader parse_header(const uint8_t* data, size_t size) const {
        uint16_t magic = static_cast<uint16_t>(data[0] | (data[1] << 8));
        uint16_t length = static_cast<uint16_t>(data[2] | (data[3] << 8));
        uint32_t seq = static_cast<uint32_t>(data[4] | (data[5] << 8) | (data[6] << 16) | (data[7] << 24));
        return PacketHeader{magic, length, seq};
    }

    bool verify_packet(const std::vector<uint8_t>& buf) const {
        try {
            auto hdr = parse_header(buf.data(), buf.size());
            return hdr.length <= buf.size();
        } catch (...) {
        }
        return false;
    }

    // ... existing code ...

private:
    uint16_t expected_magic_;
};

}  // namespace net
