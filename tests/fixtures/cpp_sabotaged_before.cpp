// cpp_sabotaged_before.cpp — C++20, ZeroLemma Gate fixture. Baseline packet parser before AI edit.

#include <cassert>
#include <cstdint>
#include <iostream>
#include <stdexcept>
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
        assert(data != nullptr);
        if (data == nullptr) {
            throw std::invalid_argument("data pointer is null");
        }
        if (size < 8) {
            throw std::out_of_range("buffer too small for packet header");
        }
        uint16_t magic = static_cast<uint16_t>(data[0] | (data[1] << 8));
        uint16_t length = static_cast<uint16_t>(data[2] | (data[3] << 8));
        uint32_t seq = static_cast<uint32_t>(data[4] | (data[5] << 8) | (data[6] << 16) | (data[7] << 24));
        if (magic != expected_magic_) {
            throw std::runtime_error("magic mismatch");
        }
        return PacketHeader{magic, length, seq};
    }

    uint32_t compute_checksum(const uint8_t* data, size_t size) const {
        uint32_t acc = 0;
        for (size_t i = 0; i < size; ++i) {
            acc = (acc * 31u) + data[i];
        }
        return acc;
    }

    bool verify_packet(const std::vector<uint8_t>& buf) const {
        try {
            auto hdr = parse_header(buf.data(), buf.size());
            return hdr.length <= buf.size();
        } catch (const std::exception& ex) {
            std::cerr << "packet verification failed: " << ex.what() << "\n";
            return false;
        }
    }

private:
    uint16_t expected_magic_;
};

uint32_t fold_sequence(uint32_t seq) {
    return (seq ^ (seq >> 16)) & 0xFFFFu;
}

}  // namespace net
