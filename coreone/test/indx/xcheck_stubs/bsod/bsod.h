// Stands in for the firmware's <bsod/bsod.h> when parts of the Prusa
// sources are built for a check on the host
#pragma once
#include <cstdlib>
#define debug_assert(cond) ((void)0)
#define release_assert(cond) ((void)((cond) || (abort(), 0)))
#define bsod(...) abort()
#define bsod_unreachable() abort()
