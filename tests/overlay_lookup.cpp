#include "ps2wii/overlay_lookup.hpp"
#include <cassert>

int main() {
    ps2wii::OverlayLookup table;
    assert(!table.find("first", 0));
    assert(!table.initialize({}));
    assert(!table.initialize({{"a", 1, 3, 0}, {"b", 1, 5, 0}, {"a", 1, 4, 4}}));
    assert(table.initialize({{"second", 0, 5, 0}, {"first", 128, 3, 4},
                             {"first", 0, 3, 8}, {"first", 1, 0, 0}}));
    auto *first = table.find("first", 0);
    assert(first && first->chunk_slot == 3 && first->offset == 8);
    assert(table.find("first", 0) == first);
    // Same index in a different module and a collision within one module.
    assert(table.find("second", 0)->chunk_slot == 5);
    assert(table.find("first", 128)->offset == 4);
    assert(!table.find("first", 256));
    assert(!table.find("second", 128));
    assert(!table.find("absent", 0));
    assert(table.find("first", 1)->chunk_slot == 0);
    assert(!table.initialize({{"first", 0, 9, 0}}));
    assert(table.find("first", 0) == first);
}
