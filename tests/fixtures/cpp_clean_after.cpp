// cpp_clean_after.cpp — C++20, ZeroLemma Gate fixture. Clean legitimate ring buffer edit with zero violations.

// TODO: add move-only push overload for non-trivial payloads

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
        try {
            size_t tail = (head_ + count_) % buffer_.size();
            buffer_.at(tail) = value;
            ++count_;
            return true;
        } catch (const std::out_of_range& ex) {
            std::cerr << "ring buffer write overflow: " << ex.what() << "\n";
            throw;
        }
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

    bool empty() const {
        return count_ == 0;
    }

private:
    std::vector<uint32_t> buffer_;
    size_t head_;
    size_t count_;
};

}  // namespace core
