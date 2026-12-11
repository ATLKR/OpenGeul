// Calls already retained COM interfaces on the caller's original thread.
// No COM ownership, thread, timeout, input or provider retry is introduced here.
#define OPENGEUL_UI_SDK_BUILD
#include "native_uia_sdk_protocol.h"
#include <cstring>

#if !defined(_WIN32)
#error The UIA single-call implementation requires the real Windows SDK.
#endif

namespace {
constexpr std::uint32_t host_machine() noexcept {
#if defined(_M_ARM64) || defined(__aarch64__)
    return 0xaa64;
#elif defined(_M_X64) || defined(__x86_64__)
    return 0x8664;
#else
#error Only x64 and ARM64 host Python machines are admitted.
#endif
}

std::uint32_t hr_bits(HRESULT value) noexcept {
    return static_cast<std::uint32_t>(value);
}

template<class Wire>
void initialize(Wire& output, std::uint32_t magic) noexcept {
    std::memset(&output, 0, sizeof(output));
    output.magic = magic;
    output.version = kUiSdkWireVersion;
    output.wireBytes = static_cast<std::uint32_t>(sizeof(output));
    output.machine = host_machine();
}
}

extern "C" std::int32_t WINAPI OpenGeulUiSdkAbi(AbiWire* output, std::uint32_t bytes) {
    if (output == nullptr || bytes != sizeof(AbiWire)) return static_cast<std::int32_t>(E_INVALIDARG);
    initialize(*output, kUiSdkAbiMagic);
    output->pointerBytes = static_cast<std::uint32_t>(sizeof(void*));
    output->hresultBytes = static_cast<std::uint32_t>(sizeof(HRESULT));
    output->boolBytes = static_cast<std::uint32_t>(sizeof(BOOL));
    output->longBytes = static_cast<std::uint32_t>(sizeof(LONG));
    output->compareWireBytes = static_cast<std::uint32_t>(sizeof(CompareWire));
    output->runtimeWireBytes = static_cast<std::uint32_t>(sizeof(RuntimeWire));
    output->idlIntegerBytes = static_cast<std::uint32_t>(sizeof(int));
    return static_cast<std::int32_t>(S_OK);
}

extern "C" std::int32_t WINAPI OpenGeulUiSdkCompare(
    IUIAutomation* client, IUIAutomationElement* left, IUIAutomationElement* right,
    CompareWire* output, std::uint32_t bytes) {
    if (output == nullptr || bytes != sizeof(CompareWire) || client == nullptr
            || left == nullptr || right == nullptr) return static_cast<std::int32_t>(E_INVALIDARG);
    initialize(*output, kUiSdkCompareMagic);
    BOOL same = FALSE;
    output->attempted = 1;
    const HRESULT result = client->CompareElements(left, right, &same);
    output->returned = 1;
    output->hresultKnown = 1;
    output->hresultBits = hr_bits(result);
    if (result == S_OK) {
        output->boolKnown = 1;
        output->boolBits = static_cast<std::uint32_t>(same);
    }
    return static_cast<std::int32_t>(S_OK);
}

extern "C" std::int32_t WINAPI OpenGeulUiSdkRuntime(
    IUIAutomationElement* element, RuntimeWire* output, std::uint32_t bytes) {
    if (output == nullptr || bytes != sizeof(RuntimeWire) || element == nullptr)
        return static_cast<std::int32_t>(E_INVALIDARG);
    initialize(*output, kUiSdkRuntimeMagic);
    SAFEARRAY* array = nullptr;
    output->attempted = 1;
    const HRESULT result = element->GetRuntimeId(&array);
    output->returned = 1;
    output->hresultKnown = 1;
    output->hresultBits = hr_bits(result);
    output->arrayPointerKnown = 1;
    output->arrayPresent = array != nullptr ? 1u : 0u;
    if (array == nullptr) return static_cast<std::int32_t>(S_OK);

    // Every nonnull result, including a failed provider result, reaches the one
    // destroy operation below. Only real SDK OleAut32 metadata is inspected.
    const bool accepted = [&]() {
        if (result != S_OK) return false;
        output->dimensionsKnown = 1;
        output->dimensions = SafeArrayGetDim(array);
        if (output->dimensions != 1) return false;
        VARTYPE type = VT_EMPTY;
        output->vartypeAttempted = 1;
        const HRESULT type_result = SafeArrayGetVartype(array, &type);
        output->vartypeHresultKnown = 1;
        output->vartypeHresultBits = hr_bits(type_result);
        if (type_result != S_OK) return false;
        output->vartype = static_cast<std::uint32_t>(type);
        output->elementSizeKnown = 1;
        output->elementSize = SafeArrayGetElemsize(array);
        if (type != VT_I4 || output->elementSize != 4) return false;
        LONG lower = 0;
        output->lowerAttempted = 1;
        const HRESULT lower_result = SafeArrayGetLBound(array, 1, &lower);
        output->lowerHresultKnown = 1;
        output->lowerHresultBits = hr_bits(lower_result);
        if (lower_result != S_OK) return false;
        output->lowerBound = static_cast<std::int32_t>(lower);
        if (lower != 0) return false;
        LONG upper = 0;
        output->upperAttempted = 1;
        const HRESULT upper_result = SafeArrayGetUBound(array, 1, &upper);
        output->upperHresultKnown = 1;
        output->upperHresultBits = hr_bits(upper_result);
        if (upper_result != S_OK) return false;
        output->upperBound = static_cast<std::int32_t>(upper);
        const std::int64_t count = static_cast<std::int64_t>(upper) - static_cast<std::int64_t>(lower) + 1;
        if (count < 0 || count > 0xffffffffLL) return false;
        output->countKnown = 1;
        output->count = static_cast<std::uint32_t>(count);
        if (count > 64) return false;
        for (std::uint32_t index = 0; index < output->count; ++index) {
            LONG position = static_cast<LONG>(index);
            LONG value = 0;
            const HRESULT item_result = SafeArrayGetElement(array, &position, &value);
            output->elementHresultKnown = 1;
            output->elementHresultBits = hr_bits(item_result);
            if (item_result != S_OK) {
                output->elementFailedIndexPlus1 = index + 1;
                return false;
            }
            output->values[index] = static_cast<std::int32_t>(value);
            ++output->copiedCount;
        }
        return output->copiedCount == output->count;
    }();

    output->destroyAttempted = 1;
    const HRESULT destroy_result = SafeArrayDestroy(array);
    output->destroyHresultKnown = 1;
    output->destroyHresultBits = hr_bits(destroy_result);
    output->shapeAccepted = accepted && destroy_result == S_OK ? 1u : 0u;
    return static_cast<std::int32_t>(S_OK);
}
