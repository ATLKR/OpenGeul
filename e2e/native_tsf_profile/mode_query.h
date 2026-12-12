#pragma once
#include <cstdint>

namespace opengeul_tsf {
constexpr int32_t kModeUnobserved = INT32_MIN;
struct Mode {
    int32_t modeStatus=1, modeManagerHresult=kModeUnobserved;
    int32_t modeCompartmentManagerHresult=kModeUnobserved, modeEnumerationHresult=kModeUnobserved;
    int32_t modeEnumerationNextHresult=kModeUnobserved, modeOpenCompartmentHresult=kModeUnobserved;
    int32_t modeConversionCompartmentHresult=kModeUnobserved, modeOpenValueHresult=kModeUnobserved;
    int32_t modeConversionValueHresult=kModeUnobserved, modeVariantClearHresult=kModeUnobserved;
    uint32_t modeEnumerationCount=0, modeInstalledMask=0, modeOpenType=0, modeConversionType=0;
    int32_t modeOpen=0, modeConversion=0;
    uint32_t modeKnown=0, modeReferencesAcquired=0, modeReferencesReleased=0;
};
struct ModeValue {int32_t hr; uint32_t type; int32_t value;};
struct ModeFailure {};
inline void ModeRequire(Mode& r, bool value, int32_t status) {
    if (!value) {if (!r.modeStatus) r.modeStatus=status; throw ModeFailure{};}
}
template<class Api> void ModeBudget(Api& api, Mode& r) {ModeRequire(r,api.WithinBudget(),2);}

// Read policy follows Suite's existing-compartment capture only. No client ID,
// activation or write API belongs to this profile probe.
template<class Api> void CaptureMode(Api& api, Mode& r) {
    r=Mode{};r.modeStatus=0;
    try {
        ModeBudget(api,r);r.modeManagerHresult=api.ExistingManager();ModeBudget(api,r);
        ModeRequire(r,r.modeManagerHresult==0 && api.HasManager(),3);
        r.modeCompartmentManagerHresult=api.CompartmentManager();ModeBudget(api,r);
        ModeRequire(r,r.modeCompartmentManagerHresult==0 && api.HasCompartmentManager(),4);
        r.modeEnumerationHresult=api.BeginEnumeration();ModeBudget(api,r);
        ModeRequire(r,r.modeEnumerationHresult==0 && api.HasEnumerator(),5);
        for (uint32_t i=0;i<64 && r.modeInstalledMask!=3;++i) {
            int key=0;r.modeEnumerationNextHresult=api.Next(key);ModeBudget(api,r);
            if (r.modeEnumerationNextHresult==1 && api.Fetched()==0) break;
            ModeRequire(r,r.modeEnumerationNextHresult==0 && api.Fetched()==1,6);
            ++r.modeEnumerationCount;
            if (key==1) r.modeInstalledMask|=1;
            if (key==2) r.modeInstalledMask|=2;
        }
        ModeRequire(r,r.modeInstalledMask==3,7);
        // Enumeration precedes GetCompartment, which can create absent entries.
        // This is not an atomic get-existing operation; a removal race can still
        // create an empty compartment. Empty/failed values never establish mode.
        r.modeOpenCompartmentHresult=api.Get(1);ModeBudget(api,r);
        ModeRequire(r,r.modeOpenCompartmentHresult==0 && api.HasCompartment(1),8);
        r.modeConversionCompartmentHresult=api.Get(2);ModeBudget(api,r);
        ModeRequire(r,r.modeConversionCompartmentHresult==0 && api.HasCompartment(2),9);
        const auto open=api.Read(1);ModeBudget(api,r);
        r.modeOpenValueHresult=open.hr;r.modeOpenType=open.type;r.modeOpen=open.value;
        ModeRequire(r,open.hr==0 && open.type==3 && (open.value==0 || open.value==1),10);
        ModeRequire(r,r.modeVariantClearHresult==0,12);
        const auto conversion=api.Read(2);ModeBudget(api,r);
        r.modeConversionValueHresult=conversion.hr;r.modeConversionType=conversion.type;
        r.modeConversion=conversion.value;
        ModeRequire(r,conversion.hr==0 && conversion.type==3,11);
        ModeRequire(r,r.modeVariantClearHresult==0,12);
    } catch (const ModeFailure&) {}
    api.Release(); // Release acquired references even after the original deadline.
    if (!r.modeStatus && (r.modeReferencesAcquired!=5 || r.modeReferencesReleased!=5 || !api.WithinBudget())) r.modeStatus=13;
    r.modeKnown=(!r.modeStatus && r.modeReferencesAcquired==5 && r.modeReferencesReleased==5) ? 1 : 0;
}
} // namespace opengeul_tsf
