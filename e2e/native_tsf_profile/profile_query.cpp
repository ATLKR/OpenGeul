#define WIN32_LEAN_AND_MEAN
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0A00
#endif
#include <windows.h>
#include <msctf.h>
#include <oleauto.h>
#include <cstring>
#include "wire.h"

using opengeul_tsf::Config;
using opengeul_tsf::State;
static_assert(sizeof(void*) == 8 && sizeof(GUID) == 16 && sizeof(LONG) == 4, "native ABI");

namespace {
constexpr GUID kProfiles = {0x33c53a50,0xf456,0x4884,{0xb0,0x49,0x85,0xfd,0x64,0x3e,0xcf,0xed}};
constexpr GUID kManager = {0x71c6e74c,0x0f28,0x11d8,{0xa8,0x2a,0x00,0x06,0x5b,0x84,0x43,0x5c}};
constexpr GUID kKeyboard = {0x34745c63,0xb2f0,0x4784,{0x8b,0x67,0x5e,0x12,0xc8,0x70,0x1a,0x31}};
constexpr wchar_t kMessage[] = L"OpenGeul.NativeTsfProfile.Query.v2";
constexpr wchar_t kCleanupMessage[] = L"OpenGeul.NativeTsfProfile.Clean.v2";
constexpr wchar_t kMapping[] = L"Local\\OpenGeul.NativeTsfProfile.v2.";

uint32_t Machine() {
#if defined(_M_ARM64) || defined(__aarch64__)
    return 0xaa64;
#elif defined(_M_X64) || defined(__x86_64__)
    return 0x8664;
#else
#error Native x64 or ARM64 required
#endif
}
bool Within(const Config& c) { return opengeul_tsf::ValidConfig(c, GetTickCount64()); }
void Fail(State* s, int32_t code) {
    InterlockedCompareExchange(reinterpret_cast<volatile LONG*>(&s->status), code, 0);
}
template<class F> bool Step(State* s, const Config& c, F operation) {
    if (!Within(c)) { Fail(s,15); return false; }
    const bool result = operation();
    if (!Within(c)) { Fail(s,15); return false; }
    return result;
}
struct OwnedHandle {
    HANDLE value = nullptr;
    State* state;
    const Config& config;
    OwnedHandle(State* s, const Config& c) : state(s), config(c) {}
    ~OwnedHandle() {
        if (value) {
            const bool before = Within(config);
            const BOOL closed = CloseHandle(value);
            if (!before || !Within(config)) Fail(state,15);
            if (!closed) Fail(state,12);
        }
    }
    OwnedHandle(const OwnedHandle&) = delete;
    OwnedHandle& operator=(const OwnedHandle&) = delete;
};
uint64_t FileTime(const FILETIME& t) { return (uint64_t(t.dwHighDateTime)<<32)|t.dwLowDateTime; }
bool Process(State* s, const Config& c, uint32_t pid, uint64_t created) {
    OwnedHandle h(s,c);
    if (!Step(s,c,[&] { h.value=OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION|SYNCHRONIZE,FALSE,pid);return h.value!=nullptr; })) return false;
    FILETIME made{},ended{},kernel{},user{};
    USHORT process=0,native=0;
    return Step(s,c,[&] {return WaitForSingleObject(h.value,0)==WAIT_TIMEOUT;})
        && Step(s,c,[&] {return GetProcessTimes(h.value,&made,&ended,&kernel,&user)!=FALSE;})
        && FileTime(made)==created
        && Step(s,c,[&] {return IsWow64Process2(h.value,&process,&native)!=FALSE;})
        && process==0 && native==c.machine;
}
bool Gui(State* s, const Config& c, DWORD tid, HWND expectedFocus) {
    GUITHREADINFO info{};info.cbSize=static_cast<DWORD>(sizeof(info));
    if (!Step(s,c,[&] {return GetGUIThreadInfo(tid,&info)!=FALSE;})) return false;
    return !(info.flags&0x1e) && !info.hwndCapture && !info.hwndMenuOwner && !info.hwndMoveSize
        && (!expectedFocus || info.hwndFocus==expectedFocus);
}
bool Target(State* s, const Config& c) {
    if (!Within(c) || c.machine!=Machine()) return false;
    if (!Process(s,c,c.workerPid,c.workerCreated) || !Process(s,c,c.rootPid,c.rootCreated)
        || !Process(s,c,c.focusPid,c.focusCreated)) return false;
    OwnedHandle workerThread(s,c);
    if (!Step(s,c,[&] {workerThread.value=OpenThread(THREAD_QUERY_LIMITED_INFORMATION|SYNCHRONIZE,FALSE,c.workerTid);return workerThread.value!=nullptr;})
        || !Step(s,c,[&] {return GetProcessIdOfThread(workerThread.value)==c.workerPid;})
        || !Step(s,c,[&] {return WaitForSingleObject(workerThread.value,0)==WAIT_TIMEOUT;})) return false;
    FILETIME workerMade{},workerEnded{},workerKernel{},workerUser{};
    if (!Step(s,c,[&] {return GetThreadTimes(workerThread.value,&workerMade,&workerEnded,&workerKernel,&workerUser)!=FALSE;})
        || FileTime(workerMade)<c.workerCreated) return false;
    if (GetCurrentProcessId()!=c.focusPid || GetCurrentThreadId()!=c.focusTid) return false;
    FILETIME made{},ended{},kernel{},user{};
    if (!Step(s,c,[&] {return GetThreadTimes(GetCurrentThread(),&made,&ended,&kernel,&user)!=FALSE;})
        || FileTime(made)!=c.focusThreadCreated) return false;
    const HWND root=reinterpret_cast<HWND>(static_cast<uintptr_t>(c.rootHwnd));
    const HWND focus=reinterpret_cast<HWND>(static_cast<uintptr_t>(c.focusHwnd));
    DWORD pid=0,tid=0;
    if (!Step(s,c,[&] {return IsWindow(root)!=FALSE && IsWindow(focus)!=FALSE;})) return false;
    if (!Step(s,c,[&] {tid=GetWindowThreadProcessId(root,&pid);return true;}) || pid!=c.rootPid || tid!=c.rootTid) return false;
    if (!Step(s,c,[&] {tid=GetWindowThreadProcessId(focus,&pid);return true;}) || pid!=c.focusPid || tid!=c.focusTid) return false;
    if (!Step(s,c,[&] {return GetAncestor(focus,GA_ROOT)==root;})
        || !Step(s,c,[&] {return GetForegroundWindow()==root;})
        || !Step(s,c,[&] {return GetFocus()==focus;})) return false;
    return Gui(s,c,c.rootTid,nullptr) && Gui(s,c,c.focusTid,focus) && Within(c);
}
class ModeApi {
    State* state;const Config& config;opengeul_tsf::Mode& receipt;
    ITfThreadMgr* manager=nullptr;ITfCompartmentMgr* compartments=nullptr;
    IEnumGUID* enumeration=nullptr;ITfCompartment* open=nullptr;ITfCompartment* conversion=nullptr;
    ULONG fetched=0;
    template<class T> void Acquired(T* value) {if (value) ++receipt.modeReferencesAcquired;}
    template<class T> void ReleaseOne(T*& value) {
        if (!value) return;
        const bool before=Within(config);value->Release();value=nullptr;++receipt.modeReferencesReleased;
        if (!before || !Within(config)) Fail(state,15);
    }
public:
    ModeApi(State* s,const Config& c):state(s),config(c),receipt(s->mode) {}
    bool WithinBudget() {if (Within(config)) return true;Fail(state,15);return false;}
    int32_t ExistingManager() {
        HMODULE module=nullptr;FARPROC address=nullptr;HRESULT hr=E_UNEXPECTED;
        if (!Step(state,config,[&] {module=GetModuleHandleW(L"msctf.dll");return module!=nullptr;})
            || !Step(state,config,[&] {address=GetProcAddress(module,"TF_GetThreadMgr");return address!=nullptr;})) return hr;
        using Existing=HRESULT (WINAPI*)(ITfThreadMgr**);
        Existing get=nullptr;static_assert(sizeof(get)==sizeof(address),"native procedure pointer ABI");
        std::memcpy(&get,&address,sizeof(get));
        Step(state,config,[&] {hr=get(&manager);Acquired(manager);return true;});return hr;
    }
    bool HasManager() const {return manager!=nullptr;}
    int32_t CompartmentManager() {
        HRESULT hr=E_UNEXPECTED;Step(state,config,[&] {hr=manager->QueryInterface(__uuidof(ITfCompartmentMgr),reinterpret_cast<void**>(&compartments));Acquired(compartments);return true;});return hr;
    }
    bool HasCompartmentManager() const {return compartments!=nullptr;}
    int32_t BeginEnumeration() {
        HRESULT hr=E_UNEXPECTED;Step(state,config,[&] {hr=compartments->EnumCompartments(&enumeration);Acquired(enumeration);return true;});return hr;
    }
    bool HasEnumerator() const {return enumeration!=nullptr;}
    int32_t Next(int& key) {
        GUID guid{};fetched=0;HRESULT hr=E_UNEXPECTED;
        Step(state,config,[&] {hr=enumeration->Next(1,&guid,&fetched);return true;});
        if (hr==S_OK && fetched==1) key=IsEqualGUID(guid,GUID_COMPARTMENT_KEYBOARD_OPENCLOSE) ? 1 :
            IsEqualGUID(guid,GUID_COMPARTMENT_KEYBOARD_INPUTMODE_CONVERSION) ? 2 : 0;
        return hr;
    }
    uint32_t Fetched() const {return fetched;}
    int32_t Get(int key) {
        auto& target=key==1 ? open : conversion;HRESULT hr=E_UNEXPECTED;
        Step(state,config,[&] {hr=compartments->GetCompartment(key==1 ? GUID_COMPARTMENT_KEYBOARD_OPENCLOSE :
            GUID_COMPARTMENT_KEYBOARD_INPUTMODE_CONVERSION,&target);Acquired(target);return true;});return hr;
    }
    bool HasCompartment(int key) const {return (key==1 ? open : conversion)!=nullptr;}
    opengeul_tsf::ModeValue Read(int key) {
        VARIANT value;VariantInit(&value);HRESULT hr=E_UNEXPECTED;
        Step(state,config,[&] {hr=(key==1 ? open : conversion)->GetValue(&value);return true;});
        const opengeul_tsf::ModeValue result{static_cast<int32_t>(hr),value.vt,value.vt==VT_I4 ? static_cast<int32_t>(value.lVal) : 0};
        const bool before=Within(config);const HRESULT cleared=VariantClear(&value);
        if (receipt.modeVariantClearHresult==opengeul_tsf::kModeUnobserved || cleared!=S_OK) receipt.modeVariantClearHresult=cleared;
        if (!before || !Within(config)) Fail(state,15);
        if (cleared!=S_OK) Fail(state,20);
        return result;
    }
    void Release() {ReleaseOne(conversion);ReleaseOne(open);ReleaseOne(enumeration);ReleaseOne(compartments);ReleaseOne(manager);}
};
void Query(State* s, const Config& c) {
    s->callbackPid=GetCurrentProcessId();s->callbackTid=GetCurrentThreadId();
    if (!Target(s,c) || s->status) {Fail(s,13);return;}
    s->preChecked=1;
    ITfInputProcessorProfileMgr* manager=nullptr;
    HRESULT hr=E_UNEXPECTED;
    const bool created=Step(s,c,[&] {hr=CoCreateInstance(kProfiles,nullptr,CLSCTX_INPROC_SERVER,kManager,reinterpret_cast<void**>(&manager));return true;});
    s->managerHresult=static_cast<int32_t>(hr);
    TF_INPUTPROCESSORPROFILE profile{};
    if (created && hr==S_OK && manager) {
        hr=E_UNEXPECTED;
        const bool read=Step(s,c,[&] {hr=manager->GetActiveProfile(kKeyboard,&profile);return true;});
        s->activeHresult=static_cast<int32_t>(hr);
        if (read && hr==S_OK) {
            s->profileType=profile.dwProfileType;s->languageId=profile.langid;
            std::memcpy(s->clsid,&profile.clsid,sizeof(s->clsid));
            std::memcpy(s->profile,&profile.guidProfile,sizeof(s->profile));
            s->profileLayout=static_cast<uint64_t>(reinterpret_cast<uintptr_t>(profile.hkl));
            if (!Step(s,c,[&] {s->layout=static_cast<uint64_t>(reinterpret_cast<uintptr_t>(GetKeyboardLayout(0)));return s->layout!=0;})) Fail(s,17);
        } else Fail(s,17);
    } else Fail(s,16);
    if (manager) {
        const bool before=Within(c);
        manager->Release();
        if (!before || !Within(c)) Fail(s,15);
    }
    if (!s->status) {ModeApi api(s,c);opengeul_tsf::CaptureMode(api,s->mode);}
    if (!Target(s,c) || s->status) {Fail(s,13);return;}
    s->postChecked=1;
}
void MappingName(wchar_t* output, uint64_t first, uint64_t second) {
    size_t at=0;for (const wchar_t value:kMapping) {output[at++]=value;if (!value) {--at;break;}}
    constexpr wchar_t hex[]=L"0123456789abcdef";
    const uint64_t values[]={first,second};
    for (uint64_t value:values) {
        for (int shift=60;shift>=0;shift-=4) output[at++]=hex[(value>>shift)&15];
    }
    output[at]=0;
}
}  // namespace

extern "C" __declspec(dllexport) uint32_t WINAPI OpenGeulTsfProfileVersion() {return opengeul_tsf::kVersion;}
extern "C" __declspec(dllexport) uint32_t WINAPI OpenGeulTsfProfileWireSize() {return static_cast<uint32_t>(sizeof(State));}
extern "C" __declspec(dllexport) uint32_t WINAPI OpenGeulTsfProfileMachine() {return Machine();}
extern "C" __declspec(dllexport) LRESULT CALLBACK OpenGeulTsfProfileHook(int code, WPARAM wparam, LPARAM lparam) {
    if (code<0 || !lparam) return CallNextHookEx(nullptr,code,wparam,lparam);
    const auto* message=reinterpret_cast<const CWPSTRUCT*>(lparam);
    const UINT queryMessage=RegisterWindowMessageW(kMessage);
    if (!queryMessage || message->message!=queryMessage) return CallNextHookEx(nullptr,code,wparam,lparam);
    const uint64_t nonce0=static_cast<uint64_t>(message->wParam);
    const uint64_t nonce1=static_cast<uint64_t>(message->lParam);
    wchar_t name[96]{};MappingName(name,nonce0,nonce1);
    HANDLE mapping=OpenFileMappingW(FILE_MAP_READ|FILE_MAP_WRITE,FALSE,name);
    if (!mapping) return CallNextHookEx(nullptr,code,wparam,lparam);
    auto* state=static_cast<State*>(MapViewOfFile(mapping,FILE_MAP_READ|FILE_MAP_WRITE,0,0,sizeof(State)));
    Config completed{};bool processed=false,closed=false;
    if (state) {
        Config config{};std::memcpy(&config,&state->config,sizeof(config));
        if (Within(config) && config.nonce0==nonce0 && config.nonce1==nonce1
            && static_cast<uint64_t>(reinterpret_cast<uintptr_t>(message->hwnd))==config.focusHwnd) {
            InterlockedIncrement(reinterpret_cast<volatile LONG*>(&state->activeCallbacks));
            if (InterlockedCompareExchange(reinterpret_cast<volatile LONG*>(&state->phase),1,0)==0) {
                InterlockedIncrement(reinterpret_cast<volatile LONG*>(&state->callbackCount));
                Query(state,config);
                if (std::memcmp(&config,&state->config,sizeof(config)) || !Within(config)) Fail(state,11);
                closed=CloseHandle(mapping)!=FALSE;mapping=nullptr;
                if (!closed) Fail(state,19);
                InterlockedExchange(reinterpret_cast<volatile LONG*>(&state->phase),2);
                InterlockedExchange(reinterpret_cast<volatile LONG*>(&state->ack),1);
                completed=config;processed=true;
            } else {
                InterlockedIncrement(reinterpret_cast<volatile LONG*>(&state->rejectionCount));Fail(state,18);
            }
            InterlockedDecrement(reinterpret_cast<volatile LONG*>(&state->activeCallbacks));
        }
        const bool unmapped=UnmapViewOfFile(state)!=FALSE;
        // This separate nonce ACK is published only after target mapping cleanup.
        // The worker also requires the original synchronous send to have returned.
        if (processed && closed && unmapped && Within(completed)) {
            const UINT cleanupMessage=RegisterWindowMessageW(kCleanupMessage);
            if (cleanupMessage && Within(completed)) {
                PostThreadMessageW(completed.workerTid,cleanupMessage,
                    static_cast<WPARAM>(completed.nonce0),static_cast<LPARAM>(completed.nonce1));
            }
        }
    }
    if (mapping) CloseHandle(mapping);
    return CallNextHookEx(nullptr,code,wparam,lparam);
}
