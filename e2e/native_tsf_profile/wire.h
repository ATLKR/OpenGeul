#pragma once
#include <cstddef>
#include <cstdint>
#include <type_traits>
#include "mode_query.h"

namespace opengeul_tsf {
constexpr uint32_t kMagic = 0x4f475446;
constexpr uint32_t kVersion = 2;
constexpr uint32_t kWireBytes = 312;
constexpr uint64_t kRuntimeMs = 30000;
constexpr int32_t kUnknownHresult = INT32_MIN;

struct alignas(8) Config {
    uint32_t magic, version, bytes, machine;
    uint32_t workerPid, rootPid, rootTid, focusPid, focusTid, workerTid;
    uint64_t workerCreated, rootCreated, focusCreated, focusThreadCreated;
    uint64_t rootHwnd, focusHwnd, startedTick, deadlineTick, nonce0, nonce1;
};
struct alignas(8) State {
    Config config;
    volatile int32_t phase, activeCallbacks, callbackCount, rejectionCount;
    volatile int32_t status;
    int32_t managerHresult, activeHresult;
    uint32_t preChecked, postChecked, callbackPid, callbackTid, profileType, languageId;
    uint32_t clsid[4], profile[4], reserved1;
    uint64_t layout, profileLayout;
    volatile uint32_t ack;
    uint32_t reserved2;
    Mode mode;
};
static_assert(std::is_standard_layout<Config>::value && std::is_standard_layout<State>::value, "wire POD");
static_assert(sizeof(Config) == 120 && alignof(Config) == 8, "config ABI");
static_assert(sizeof(State) == kWireBytes && alignof(State) == 8, "state ABI");
static_assert(offsetof(Config, workerCreated) == 40 && offsetof(Config, nonce1) == 112, "config offsets");
static_assert(offsetof(State, phase) == 120 && offsetof(State, clsid) == 172, "state offsets");
static_assert(offsetof(State, layout) == 208 && offsetof(State, ack) == 224, "publication offsets");
static_assert(sizeof(Mode)==76 && offsetof(State,mode)==232, "v2 appended mode ABI");

constexpr bool ValidConfig(const Config& c, uint64_t now) {
    return c.magic == kMagic && c.version == kVersion && c.bytes == kWireBytes
        && (c.machine == 0x8664 || c.machine == 0xaa64) && c.workerTid
        && c.workerPid && c.rootPid && c.rootTid && c.focusPid && c.focusTid
        && c.workerPid != c.rootPid && c.workerPid != c.focusPid
        && c.workerCreated && c.rootCreated && c.focusCreated >= c.rootCreated
        && (c.rootPid != c.focusPid || c.rootCreated == c.focusCreated)
        && c.focusThreadCreated >= c.focusCreated && c.rootHwnd && c.focusHwnd
        && (c.nonce0 || c.nonce1) && c.deadlineTick > c.startedTick
        && c.deadlineTick - c.startedTick <= kRuntimeMs
        && now >= c.startedTick && now < c.deadlineTick;
}
}  // namespace opengeul_tsf
