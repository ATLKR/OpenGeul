// Synthetic providers through SDK-named C interfaces, plus real OleAut32 arrays.
// This is not a live UIA/provider, COM-apartment or customer-document test.
#define CINTERFACE
#include "native_uia_sdk_protocol.h"
#include <cstdio>
#include <cstring>
#include <limits>

namespace {
unsigned checks = 0;
unsigned failures = 0;

void check(bool passed) {
    ++checks;
    if (!passed) ++failures;
}

std::uint32_t bits(HRESULT result) { return static_cast<std::uint32_t>(result); }

struct FakeAutomation {
    IUIAutomation iface;
    unsigned queryCalls;
    unsigned addCalls;
    unsigned releaseCalls;
    unsigned compareCalls;
    HRESULT result;
    BOOL comparison;
    IUIAutomationElement* left;
    IUIAutomationElement* right;
};

struct FakeElement {
    IUIAutomationElement iface;
    unsigned queryCalls;
    unsigned addCalls;
    unsigned releaseCalls;
    unsigned runtimeCalls;
    HRESULT result;
    SAFEARRAY* nextArray;
};

static_assert(offsetof(FakeAutomation, iface) == 0, "SDK interface is the first member");
static_assert(offsetof(FakeElement, iface) == 0, "SDK interface is the first member");

FakeAutomation* automation(IUIAutomation* self) {
    return static_cast<FakeAutomation*>(static_cast<void*>(self));
}
FakeElement* element(IUIAutomationElement* self) {
    return static_cast<FakeElement*>(static_cast<void*>(self));
}

HRESULT STDMETHODCALLTYPE query_automation(IUIAutomation* self, REFIID, void** output) {
    ++automation(self)->queryCalls;
    if (output != nullptr) *output = nullptr;
    return E_NOINTERFACE;
}
ULONG STDMETHODCALLTYPE add_automation(IUIAutomation* self) {
    ++automation(self)->addCalls;
    return 1;
}
ULONG STDMETHODCALLTYPE release_automation(IUIAutomation* self) {
    ++automation(self)->releaseCalls;
    return 1;
}
HRESULT STDMETHODCALLTYPE compare_elements(IUIAutomation* self, IUIAutomationElement* left,
                                           IUIAutomationElement* right, BOOL* output) {
    FakeAutomation* value = automation(self);
    ++value->compareCalls;
    check(left == value->left && right == value->right);
    check(output != nullptr && *output == FALSE);
    *output = value->comparison;
    return value->result;
}

HRESULT STDMETHODCALLTYPE query_element(IUIAutomationElement* self, REFIID, void** output) {
    ++element(self)->queryCalls;
    if (output != nullptr) *output = nullptr;
    return E_NOINTERFACE;
}
ULONG STDMETHODCALLTYPE add_element(IUIAutomationElement* self) {
    ++element(self)->addCalls;
    return 1;
}
ULONG STDMETHODCALLTYPE release_element(IUIAutomationElement* self) {
    ++element(self)->releaseCalls;
    return 1;
}
HRESULT STDMETHODCALLTYPE runtime_id(IUIAutomationElement* self, SAFEARRAY** output) {
    FakeElement* value = element(self);
    ++value->runtimeCalls;
    check(output != nullptr && *output == nullptr);
    *output = value->nextArray;
    value->nextArray = nullptr;
    return value->result;
}

IUIAutomationVtbl automation_table() {
    IUIAutomationVtbl table{};
    table.QueryInterface = query_automation;
    table.AddRef = add_automation;
    table.Release = release_automation;
    table.CompareElements = compare_elements;
    return table;
}
IUIAutomationElementVtbl element_table() {
    IUIAutomationElementVtbl table{};
    table.QueryInterface = query_element;
    table.AddRef = add_element;
    table.Release = release_element;
    table.GetRuntimeId = runtime_id;
    return table;
}

IUIAutomationVtbl automation_methods = automation_table();
IUIAutomationElementVtbl element_methods = element_table();

FakeElement make_element(SAFEARRAY* array = nullptr, HRESULT result = S_OK) {
    FakeElement value{};
    value.iface.lpVtbl = &element_methods;
    value.nextArray = array;
    value.result = result;
    return value;
}

LONG sample(ULONG index) {
    switch (index % 4) {
    case 0: return (std::numeric_limits<LONG>::min)();
    case 1: return -1;
    case 2: return 0;
    default: return (std::numeric_limits<LONG>::max)();
    }
}

SAFEARRAY* long_array(ULONG count, LONG lower = 0) {
    SAFEARRAY* array = SafeArrayCreateVector(VT_I4, lower, count);
    check(array != nullptr);
    if (array == nullptr) return nullptr;
    for (ULONG index = 0; index < count; ++index) {
        LONG at = lower + static_cast<LONG>(index);
        LONG value = sample(index);
        check(SafeArrayPutElement(array, &at, &value) == S_OK);
    }
    return array;
}

void no_reference_calls(const FakeElement& value) {
    check(value.queryCalls == 0);
    check(value.addCalls == 0);
    check(value.releaseCalls == 0);
}

void compare_case(HRESULT result, BOOL comparison) {
    FakeElement left = make_element();
    FakeElement right = make_element();
    FakeAutomation client{};
    client.iface.lpVtbl = &automation_methods;
    client.result = result;
    client.comparison = comparison;
    client.left = &left.iface;
    client.right = &right.iface;
    CompareWire wire{};
    const std::int32_t transport = OpenGeulUiSdkCompare(&client.iface, &left.iface,
        &right.iface, &wire, static_cast<std::uint32_t>(sizeof(wire)));
    check(transport == S_OK);
    check(wire.magic == kUiSdkCompareMagic && wire.version == 1 && wire.wireBytes == sizeof(wire));
    check(wire.machine == 0x8664 || wire.machine == 0xaa64);
    check(client.compareCalls == 1);
    check(wire.attempted == 1 && wire.returned == 1 && wire.hresultKnown == 1);
    check(wire.hresultBits == bits(result));
    check(wire.boolKnown == (result == S_OK ? 1u : 0u));
    check(wire.boolBits == (result == S_OK ? static_cast<std::uint32_t>(comparison) : 0u));
    for (const std::uint32_t word : wire.reserved) check(word == 0);
    check(client.queryCalls == 0 && client.addCalls == 0 && client.releaseCalls == 0);
    no_reference_calls(left);
    no_reference_calls(right);
}

RuntimeWire observe(SAFEARRAY* array, HRESULT result = S_OK) {
    FakeElement provider = make_element(array, result);
    RuntimeWire wire{};
    const std::int32_t transport = OpenGeulUiSdkRuntime(&provider.iface, &wire,
        static_cast<std::uint32_t>(sizeof(wire)));
    check(transport == S_OK);
    check(wire.magic == kUiSdkRuntimeMagic && wire.version == 1 && wire.wireBytes == sizeof(wire));
    check(wire.machine == 0x8664 || wire.machine == 0xaa64);
    check(provider.runtimeCalls == 1);
    no_reference_calls(provider);
    check(wire.attempted == 1 && wire.returned == 1 && wire.hresultKnown == 1);
    check(wire.hresultBits == bits(result));
    check(wire.arrayPointerKnown == 1 && wire.arrayPresent == (array != nullptr ? 1u : 0u));
    check(wire.destroyAttempted == (array != nullptr ? 1u : 0u));
    check(wire.destroyHresultKnown == (array != nullptr ? 1u : 0u));
    for (const std::uint32_t word : wire.reserved) check(word == 0);
    for (std::uint32_t index = wire.copiedCount; index < 64; ++index) check(wire.values[index] == 0);
    if (result != S_OK) {
        check(wire.dimensionsKnown == 0 && wire.vartypeAttempted == 0 && wire.elementSizeKnown == 0);
        check(wire.lowerAttempted == 0 && wire.upperAttempted == 0 && wire.countKnown == 0);
        check(wire.elementHresultKnown == 0 && wire.shapeAccepted == 0);
    }
    return wire;
}

void invalid_transport() {
    AbiWire abi{};
    check(OpenGeulUiSdkAbi(nullptr, static_cast<std::uint32_t>(sizeof(abi))) == E_INVALIDARG);
    std::memset(&abi, 0xa5, sizeof(abi));
    AbiWire unchanged = abi;
    check(OpenGeulUiSdkAbi(&abi, 0) == E_INVALIDARG);
    check(std::memcmp(&abi, &unchanged, sizeof(abi)) == 0);
    check(OpenGeulUiSdkAbi(&abi, static_cast<std::uint32_t>(sizeof(abi))) == S_OK);
    check(abi.magic == kUiSdkAbiMagic && abi.version == 1 && abi.wireBytes == sizeof(abi));
    check(abi.machine == 0x8664 || abi.machine == 0xaa64);
    check(abi.pointerBytes == 8 && abi.hresultBytes == 4 && abi.boolBytes == 4 && abi.longBytes == 4);
    check(abi.compareWireBytes == 64 && abi.runtimeWireBytes == 416 && abi.idlIntegerBytes == 4);
    for (const std::uint32_t word : abi.reserved) check(word == 0);
    FakeElement value = make_element();
    FakeAutomation client{};
    client.iface.lpVtbl = &automation_methods;
    CompareWire comparison{};
    std::memset(&comparison, 0xa5, sizeof(comparison));
    const CompareWire old_comparison = comparison;
    check(OpenGeulUiSdkCompare(nullptr, &value.iface, &value.iface, &comparison, 64) == E_INVALIDARG);
    check(OpenGeulUiSdkCompare(&client.iface, nullptr, &value.iface, &comparison, 64) == E_INVALIDARG);
    check(OpenGeulUiSdkCompare(&client.iface, &value.iface, nullptr, &comparison, 64) == E_INVALIDARG);
    check(OpenGeulUiSdkCompare(&client.iface, &value.iface, &value.iface, nullptr, 64) == E_INVALIDARG);
    check(OpenGeulUiSdkCompare(&client.iface, &value.iface, &value.iface, &comparison, 63) == E_INVALIDARG);
    check(std::memcmp(&comparison, &old_comparison, sizeof(comparison)) == 0);
    check(client.compareCalls == 0);
    RuntimeWire runtime{};
    std::memset(&runtime, 0xa5, sizeof(runtime));
    const RuntimeWire old_runtime = runtime;
    check(OpenGeulUiSdkRuntime(nullptr, &runtime, 416) == E_INVALIDARG);
    check(OpenGeulUiSdkRuntime(&value.iface, nullptr, 416) == E_INVALIDARG);
    check(OpenGeulUiSdkRuntime(&value.iface, &runtime, 415) == E_INVALIDARG);
    check(std::memcmp(&runtime, &old_runtime, sizeof(runtime)) == 0);
    check(value.runtimeCalls == 0);
    no_reference_calls(value);
}

void runtime_cases() {
    RuntimeWire wire = observe(nullptr);
    check(wire.arrayPresent == 0 && wire.shapeAccepted == 0 && wire.dimensionsKnown == 0);
    wire = observe(nullptr, E_FAIL);
    check(wire.destroyAttempted == 0);
    wire = observe(long_array(2), E_FAIL);
    check(wire.destroyHresultBits == bits(S_OK));
    wire = observe(long_array(2), S_FALSE);
    check(wire.destroyHresultBits == bits(S_OK));

    SAFEARRAY* empty = long_array(0);
    wire = observe(empty);
    check(wire.shapeAccepted == 1 && wire.countKnown == 1 && wire.count == 0 && wire.copiedCount == 0);
    check(wire.lowerBound == 0 && wire.upperBound == -1 && wire.elementHresultKnown == 0);
    check(wire.destroyHresultBits == bits(S_OK));

    wire = observe(long_array(64));
    check(wire.shapeAccepted == 1 && wire.count == 64 && wire.copiedCount == 64);
    check(wire.elementHresultKnown == 1 && wire.elementHresultBits == bits(S_OK));
    for (ULONG index = 0; index < 64; ++index) check(wire.values[index] == sample(index));

    wire = observe(long_array(65));
    check(wire.shapeAccepted == 0 && wire.countKnown == 1 && wire.count == 65 && wire.copiedCount == 0);
    check(wire.elementHresultKnown == 0 && wire.destroyHresultBits == bits(S_OK));

    wire = observe(long_array(2, 3));
    check(wire.lowerBound == 3 && wire.lowerHresultKnown == 1 && wire.upperAttempted == 0);
    check(wire.shapeAccepted == 0 && wire.copiedCount == 0);

    SAFEARRAYBOUND bounds[2] = {{2, 0}, {2, 0}};
    SAFEARRAY* matrix = SafeArrayCreate(VT_I4, 2, bounds);
    check(matrix != nullptr);
    wire = observe(matrix);
    check(wire.dimensionsKnown == 1 && wire.dimensions == 2 && wire.vartypeAttempted == 0);
    check(wire.shapeAccepted == 0 && wire.destroyHresultBits == bits(S_OK));

    SAFEARRAY* doubles = SafeArrayCreateVector(VT_R8, 0, 2);
    check(doubles != nullptr);
    wire = observe(doubles);
    check(wire.vartypeHresultKnown == 1 && wire.vartype == VT_R8 && wire.elementSize == 8);
    check(wire.shapeAccepted == 0 && wire.copiedCount == 0);

    SAFEARRAY* locked = long_array(1);
    if (locked != nullptr) {
        const HRESULT locked_result = SafeArrayLock(locked);
        check(locked_result == S_OK);
        if (locked_result == S_OK) {
            wire = observe(locked);
            check(wire.copiedCount == 1 && wire.shapeAccepted == 0 && wire.destroyAttempted == 1);
            check(wire.destroyHresultBits == bits(DISP_E_ARRAYISLOCKED));
            // Only the fixture repairs its deliberate lock; the production
            // operation never unlocks or retries a failed array destruction.
            check(SafeArrayUnlock(locked) == S_OK);
            check(SafeArrayDestroy(locked) == S_OK);
        } else {
            check(SafeArrayDestroy(locked) == S_OK);
        }
    }
    // Invalid descriptors and impossible metadata errors are not fabricated.
    // Their wire prefixes are validated separately by the consumer codec.
}
}

int main() {
    invalid_transport();
    compare_case(S_OK, FALSE);
    compare_case(S_OK, TRUE);
    compare_case(S_OK, static_cast<BOOL>(-1));
    compare_case(E_FAIL, TRUE);
    compare_case(S_FALSE, TRUE);
    runtime_cases();
    std::printf("{\"schemaVersion\":1,\"checks\":%u,\"failures\":%u}\n", checks, failures);
    return failures == 0 ? 0 : 1;
}
