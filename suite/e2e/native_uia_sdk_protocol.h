#pragma once

#include <cstddef>
#include <cstdint>
#include <type_traits>

// Fixed little-endian Win64 wire. No pointer, text, document or COM identity is
// returned. Unknown fields remain zero and require their explicit known flag.
struct AbiWire {
    std::uint32_t magic;
    std::uint32_t version;
    std::uint32_t wireBytes;
    std::uint32_t machine;
    std::uint32_t pointerBytes;
    std::uint32_t hresultBytes;
    std::uint32_t boolBytes;
    std::uint32_t longBytes;
    std::uint32_t compareWireBytes;
    std::uint32_t runtimeWireBytes;
    std::uint32_t idlIntegerBytes;
    std::uint32_t reserved[5];
};

struct CompareWire {
    std::uint32_t magic;
    std::uint32_t version;
    std::uint32_t wireBytes;
    std::uint32_t machine;
    std::uint32_t attempted;
    std::uint32_t returned;
    std::uint32_t hresultKnown;
    std::uint32_t hresultBits;
    std::uint32_t boolKnown;
    std::uint32_t boolBits;
    std::uint32_t reserved[6];
};

struct RuntimeWire {
    std::uint32_t magic;
    std::uint32_t version;
    std::uint32_t wireBytes;
    std::uint32_t machine;
    std::uint32_t attempted;
    std::uint32_t returned;
    std::uint32_t hresultKnown;
    std::uint32_t hresultBits;
    std::uint32_t arrayPointerKnown;
    std::uint32_t arrayPresent;
    std::uint32_t dimensionsKnown;
    std::uint32_t dimensions;
    std::uint32_t vartypeAttempted;
    std::uint32_t vartypeHresultKnown;
    std::uint32_t vartypeHresultBits;
    std::uint32_t vartype;
    std::uint32_t elementSizeKnown;
    std::uint32_t elementSize;
    std::uint32_t lowerAttempted;
    std::uint32_t lowerHresultKnown;
    std::uint32_t lowerHresultBits;
    std::int32_t lowerBound;
    std::uint32_t upperAttempted;
    std::uint32_t upperHresultKnown;
    std::uint32_t upperHresultBits;
    std::int32_t upperBound;
    std::uint32_t countKnown;
    std::uint32_t count;
    std::uint32_t copiedCount;
    std::uint32_t elementHresultKnown;
    std::uint32_t elementHresultBits;
    std::uint32_t elementFailedIndexPlus1;
    std::uint32_t destroyAttempted;
    std::uint32_t destroyHresultKnown;
    std::uint32_t destroyHresultBits;
    std::uint32_t shapeAccepted;
    std::uint32_t reserved[4];
    std::int32_t values[64];
};

constexpr std::uint32_t kUiSdkWireVersion = 1;
constexpr std::uint32_t kUiSdkAbiMagic = 0x55494142;
constexpr std::uint32_t kUiSdkCompareMagic = 0x55494331;
constexpr std::uint32_t kUiSdkRuntimeMagic = 0x55495231;

static_assert(sizeof(std::uint32_t) == 4 && sizeof(std::int32_t) == 4, "DWORD wire width");
static_assert(std::is_standard_layout<AbiWire>::value, "ABI wire layout");
static_assert(std::is_standard_layout<CompareWire>::value, "Comparison wire layout");
static_assert(std::is_standard_layout<RuntimeWire>::value, "Runtime wire layout");
static_assert(sizeof(AbiWire) == 64 && alignof(AbiWire) == 4, "ABI wire size");
static_assert(sizeof(CompareWire) == 64 && alignof(CompareWire) == 4, "Comparison wire size");
static_assert(sizeof(RuntimeWire) == 416 && alignof(RuntimeWire) == 4, "Runtime wire size");
static_assert(offsetof(AbiWire, machine) == 12 && offsetof(AbiWire, reserved) == 44, "ABI field offsets");
static_assert(offsetof(CompareWire, hresultBits) == 28 && offsetof(CompareWire, boolBits) == 36, "Comparison offsets");
static_assert(offsetof(CompareWire, reserved) == 40, "Comparison reserved offset");
static_assert(offsetof(RuntimeWire, lowerBound) == 84 && offsetof(RuntimeWire, upperBound) == 100, "Signed bounds offsets");
static_assert(offsetof(RuntimeWire, count) == 108 && offsetof(RuntimeWire, shapeAccepted) == 140, "Runtime field offsets");
static_assert(offsetof(RuntimeWire, reserved) == 144 && offsetof(RuntimeWire, values) == 160, "Runtime payload offset");

#if defined(_WIN32)
#include <Windows.h>
#include <OleAuto.h>
#include <UIAutomation.h>

static_assert(sizeof(void*) == 8, "Only the admitted Win64 host ABI is supported");
static_assert(sizeof(HRESULT) == 4 && sizeof(BOOL) == 4 && sizeof(LONG) == 4, "Windows SDK scalar widths");
static_assert(sizeof(int) == 4, "IDL integer width");

#if defined(OPENGEUL_UI_SDK_BUILD)
#define OPENGEUL_UI_SDK_EXPORT __declspec(dllexport)
#else
#define OPENGEUL_UI_SDK_EXPORT
#endif

extern "C" {
OPENGEUL_UI_SDK_EXPORT std::int32_t WINAPI OpenGeulUiSdkAbi(AbiWire* output, std::uint32_t bytes);
OPENGEUL_UI_SDK_EXPORT std::int32_t WINAPI OpenGeulUiSdkCompare(
    IUIAutomation* client, IUIAutomationElement* left, IUIAutomationElement* right,
    CompareWire* output, std::uint32_t bytes);
OPENGEUL_UI_SDK_EXPORT std::int32_t WINAPI OpenGeulUiSdkRuntime(
    IUIAutomationElement* element, RuntimeWire* output, std::uint32_t bytes);
}
#endif
