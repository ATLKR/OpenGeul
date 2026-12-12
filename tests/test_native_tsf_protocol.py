"""Pure numeric contracts; no Windows application or hook is executed."""
import copy
import ctypes as C
import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('tsf_protocol_tested', ROOT/'e2e/native_tsf_profile/protocol.py')
p = importlib.util.module_from_spec(spec); spec.loader.exec_module(p)


def request():
    row = dict(schemaVersion=2, machine=0xAA64, rootPid=100, rootTid=101, rootCreated=1000, rootHwnd=2**40+1,
        focusPid=200, focusTid=201, focusCreated=1100, focusThreadCreated=1200, focusHwnd=2**40+2,
        startedTick=5000, deadlineTick=35000, nonce0=2**63+3, nonce1=7)
    row.update({f'dllHash{i}': i+1 for i in range(8)})
    return row


def response():
    row = request()
    row.update({key: 0 for key in p.RESPONSE_FIELDS if key not in row})
    row.update(status=0, workerPid=300, workerTid=301, workerCreated=1300, finishedTick=6000,
        nativeAck=1, nativePhase=2, callbackCount=1, callbackPid=200, callbackTid=201,
        preChecked=1, postChecked=1, workerPreChecked=1, workerPostChecked=1,
        profileType=1, languageId=0x0412, layout=0x04120412,
        hookInstalled=1, dispatchReturned=1, hookRemoved=1, quiescent=1, mappingClosed=1,
        dllReleased=1, handlesClosed=1, targetCleanupAck=1, cleanupAck=1,
        win32ApiCode=0,win32ErrorKnown=1,win32Error=0)
    row.update({f'clsid{i}': i+10 for i in range(4)})
    row.update({f'profile{i}': i+20 for i in range(4)})
    row.update(modeKnown=1,modeEnumerationCount=2,modeInstalledMask=3,modeOpenType=3,
        modeConversionType=3,modeOpen=1,modeConversion=1,modeReferencesAcquired=5,modeReferencesReleased=5)
    return row


class ProtocolTests(unittest.TestCase):
    def success(self, row, **changes):
        options = dict(worker_pid=300, worker_created=1300, expected_clsid_words=(10,11,12,13),
            expected_profile_words=(20,21,22,23), now_tick=6100)
        options.update(changes)
        return p.require_success(row, request(), **options)

    def test_abi_matches_fixed_windows_widths_and_high_handles(self):
        self.assertEqual((C.sizeof(p.WireConfig), C.alignment(p.WireConfig)), (120,8))
        self.assertEqual((C.sizeof(p.WireMode), C.alignment(p.WireMode)), (76,4))
        self.assertEqual((C.sizeof(p.WireState), C.alignment(p.WireState)), (312,8))
        for field, offset in (('phase',120),('clsid',172),('layout',208),('ack',224)):
            self.assertEqual(getattr(p.WireState, field).offset, offset)
        self.assertEqual(p.WireState.mode.offset,232)

    def test_v1_request_and_response_cannot_satisfy_v2(self):
        with self.assertRaises(ValueError):p.encode_request({**request(),'schemaVersion':1})
        with self.assertRaises(ValueError):p.parse_response(p._encode({**response(),'schemaVersion':1}))

    def test_only_concrete_successful_current_mode_becomes_a_boolean(self):
        for opened,conversion,native in ((1,1,True),(1,0,False),(0,1,False)):
            row=response();row.update(modeOpen=opened,modeConversion=conversion)
            self.assertIs(p.require_current_mode(p.mode_observation(row)),native)
        row=response();row.update(p.empty_mode())
        self.assertIs(self.success(row),row) # Unknown mode does not invent a profile failure.
        with self.assertRaisesRegex(ValueError,'current mode is unknown'):p.require_current_mode(p.mode_observation(row))
        for key,value in (('modeOpenValueHresult',-1),('modeConversionType',0),('modeOpenType',0),
                ('modeVariantClearHresult',-1),('modeReferencesReleased',4),('modeOpen',2)):
            row=response();row[key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):p.require_current_mode(p.mode_observation(row))

    def test_mode_record_retains_same_callback_owner_and_generation(self):
        row=p.mode_observation(response())
        self.assertEqual(row['focusThreadCreated'],1200)
        for key,value in (('schemaVersion',1),('callbackPid',100),('callbackTid',202),
                ('focusThreadCreated',1000),('postChecked',0),('focusCreated',0),('modeKnown',True),('acceptanceEligible',1)):
            with self.subTest(key=key),self.assertRaises(ValueError):p.require_current_mode({**row,key:value})

    def test_guid_memory_order_and_sha_words_are_explicit(self):
        self.assertEqual(p.guid_words('{11223344-5566-7788-99AA-BBCCDDEEFF00}'),
            (0x11223344,0x77885566,0xCCBBAA99,0x00FFEEDD))
        self.assertEqual(p.sha256_words(bytes(range(32))), tuple(int.from_bytes(bytes(range(i,i+4)),'big') for i in range(0,32,4)))

    def test_closed_request_roundtrip_and_exact_30_second_boundary(self):
        raw = p.encode_request(request())
        self.assertLessEqual(len(raw),4096)
        self.assertEqual(p.decode_request(raw,now_tick=5000),request())
        for now in (4999,35000):
            with self.subTest(now=now), self.assertRaises(ValueError): p.decode_request(raw,now_tick=now)

    def test_invalid_types_scope_generation_nonce_and_renewed_budget_reject(self):
        for field, value in (('schemaVersion',True),('machine',0x14c),('rootPid',0),('focusTid',2**32),
                ('focusCreated',999),('focusThreadCreated',1099),('deadlineTick',35001),('nonce0',0)):
            row=request(); row[field]=value
            if field=='nonce0': row['nonce1']=0
            with self.subTest(field=field), self.assertRaises(ValueError): p.encode_request(row)
        for changed in ({**request(),'extra':1}, {k:v for k,v in request().items() if k!='rootTid'}):
            with self.assertRaises(ValueError): p.encode_request(changed)

    def test_duplicate_nonfinite_oversize_and_nonobject_json_reject(self):
        for raw in (b'{"schemaVersion":1,"schemaVersion":1}',b'{"x":NaN}',b'[]',b' '*4097,b'\xff'):
            with self.subTest(size=len(raw)), self.assertRaises(ValueError): p.decode_request(raw,now_tick=5000)

    def test_complete_measured_response_matches_expected_profile_and_nonce(self):
        row=response()
        self.assertIs(self.success(row),row)
        self.assertEqual(p.parse_response(json.dumps(row).encode()),row)

    def test_foreign_expired_partial_cleanup_and_nonactual_profile_never_qualify(self):
        for field, value in (('nonce0',1),('rootCreated',1001),('focusThreadCreated',1201),('workerPid',301),
                ('callbackPid',100),('callbackTid',202),('nativeAck',0),('nativePhase',1),('callbackCount',2),
                ('rejectionCount',1),('activeCallbacks',1),('preChecked',0),('postChecked',0),
                ('workerPreChecked',0),('workerPostChecked',0),('hookRemoved',0),('quiescent',0),
                ('mappingClosed',0),('dllReleased',0),('handlesClosed',0),('targetCleanupAck',0),('cleanupAck',0),
                ('managerHresult',-1),('activeHresult',p.UNKNOWN_HRESULT),('profileType',2),
                ('languageId',0x0409),('layout',0x04090409),('clsid0',999),('profile0',999),
                ('finishedTick',35000),('status',1),('nativeStatus',1)):
            row=response(); row[field]=value
            with self.subTest(field=field), self.assertRaises(ValueError): self.success(row)
        with self.assertRaises(ValueError): self.success(response(),now_tick=35000)

    def test_response_never_coerces_or_exports_opaque_values(self):
        class Opaque:
            def __int__(self): raise AssertionError('coercion')
            def __str__(self): raise AssertionError('representation')
        row=response(); row['workerPid']=Opaque()
        with self.assertRaises(ValueError): self.success(row)
        row=response(); row['unexpected']='private'
        with self.assertRaises(ValueError): self.success(row)


if __name__ == '__main__': unittest.main()
