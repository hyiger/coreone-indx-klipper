// Runs the spool join bookkeeping of the Prusa firmware (the functions
// that prusa_join_xcheck.py cut out of spool_join.cpp) on the operations
// that it reads, and prints the joins after each of them.
//
// This file may be distributed under the terms of the GNU GPLv3 license.
#include <algorithm>
#include <array>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <iterator>
#include <limits>
#include <mutex>
#include <optional>

// What the code needs of the firmware
#define EXTRUDERS 8
#define debug_assert(cond) assert(cond)

namespace freertos {
struct Mutex {
    void lock() {}
    void unlock() {}
};
} // namespace freertos

struct VirtualToolIndex {
    static constexpr uint8_t count = EXTRUDERS;
    uint8_t raw;
    static VirtualToolIndex from_raw(uint8_t raw) { return { raw }; }
    bool is_enabled() const { return true; }
};

// (as in spool_join.hpp, without what is not built here)
class SpoolJoin {
public:
    struct join_config_t {
        uint8_t spool_1;
        uint8_t spool_2;
    };
    static constexpr uint8_t reset_value { std::numeric_limits<uint8_t>::max() };
    SpoolJoin() { reset(); }
    void reset();
    bool add_join(uint8_t spool_1, uint8_t spool_2);
    bool reroute_joins_containing(uint8_t spool);
    bool remove_join_chain_containing(uint8_t spool);
    uint8_t get_first_spool_1_from_chain(uint8_t spool_2) const;
    uint8_t get_last_spool_2_from_chain(uint8_t spool_1) const;
    std::optional<uint8_t> get_spool_2(uint8_t spool_1) const;
    uint8_t get_num_joins() const { return num_joins; }
    join_config_t get_join_nr(uint8_t join_nr) const { return joins[join_nr]; }

private:
    bool remove_join_chain_containing_unlocked(uint8_t spool);
    uint8_t get_last_spool_2_from_chain_unlocked(uint8_t spool_1) const;
    uint8_t get_first_spool_1_from_chain_unlocked(uint8_t spool_2) const;
    std::optional<uint8_t> get_spool_2_unlocked(uint8_t spool_1) const;
    void remove_join_at(size_t idx);

    mutable freertos::Mutex mutex;
    uint8_t num_joins;
    std::array<join_config_t, EXTRUDERS - 1> joins;
};

#include "spool_join_extract.inc"

int main() {
    SpoolJoin spool_join;
    char op;
    int a, b;
    while (scanf(" %c %d %d", &op, &a, &b) == 3) {
        int res = -1;
        switch (op) {
        case 'a':
            res = spool_join.add_join(a, b);
            break;
        case 'r':
            res = spool_join.reroute_joins_containing(a);
            break;
        case 'c':
            res = spool_join.remove_join_chain_containing(a);
            break;
        case 'x':
            spool_join.reset();
            break;
        }
        printf("%d", res);
        // The joins, by their first spool, and the ends of its chain
        for (int spool = 0; spool < EXTRUDERS; spool++) {
            const auto spool_2 = spool_join.get_spool_2(spool);
            printf(" %d:%d:%d", spool_2 ? *spool_2 : -1,
                spool_join.get_first_spool_1_from_chain(spool),
                spool_join.get_last_spool_2_from_chain(spool));
        }
        printf(" %d\n", spool_join.get_num_joins());
    }
    return 0;
}
