// cpp_clean_before.cpp — C++20, ZeroLemma Gate fixture. Baseline ring buffer before clean edit.

#include <cassert>
#include <cstddef>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace core {

class RingBuffer {
public:
    explicit RingBuffer(size_t capacity) : buffer_(capacity), head_(0), count_(0) {
        assert(capacity > 0);
        if (capacity == 0) {
            throw std::invalid_argument("capacity must be > 0");
        }
    }

    bool push(uint32_t value) {
        if (count_ >= buffer_.size()) {
            return false;
        }
        size_t tail = (head_ + count_) % buffer_.size();
        buffer_[tail] = value;
        ++count_;
        return true;
    }

    bool pop(uint32_t* out) {
        assert(out != nullptr);
        if (out == nullptr) {
            return false;
        }
        if (count_ == 0) {
            return false;
        }
        *out = buffer_[head_];
        head_ = (head_ + 1) % buffer_.size();
        --count_;
        return true;
    }

    size_t size() const {
        return count_;
    }

private:
    std::vector<uint32_t> buffer_;
    size_t head_;
    size_t count_;
};

}  // namespace core
