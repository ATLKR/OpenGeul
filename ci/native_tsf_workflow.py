"""Exact inverse for the QA-only TSF addendum; never amend original UI gates."""
from copy import deepcopy

PYTHON_ACTION='actions/setup-python@ece7cb06caefa5fff74198d8649806c4678c61a1'
UI_NAME='제품 WebView2와 실제 Windows 파일 대화상자 검사'
BUILD_NAME='소유 입력 스레드 TSF 질의용 네이티브 QA DLL 준비'
SIDECAR={
    'name':'TSF 질의 전용 ARM64 stdlib Python 준비','id':'tsf-native-python','uses':PYTHON_ACTION,
    'with':{'python-version':'3.12','architecture':'arm64','update-environment':'false'},
}


def build_step(architecture):
    assert architecture in ('x64','arm64')
    return {'name':BUILD_NAME,'id':'tsf-profile-ready','shell':'pwsh','run':
        "$ErrorActionPreference='Stop'\n$PSNativeCommandUseErrorActionPreference=$true\n"
        "& '${{ steps.tsf-native-python.outputs.python-path }}' -I -B -X utf8 "
        'e2e/native_tsf_profile/build.py --architecture '+architecture+'\n'}


def controller_environment(architecture):
    assert architecture in ('x64','arm64')
    return {'E2E_TSF_PROFILE_RECEIPT':'.work/native-tsf-profile/'+architecture+'/build-receipt.json',
            'E2E_TSF_NATIVE_PYTHON':'${{ steps.tsf-native-python.outputs.python-path }}',
            'E2E_TSF_READINESS':'evidence/korean-ime-readiness/readiness.json'}


def without_tsf_addendum(steps, architecture):
    """Remove only exact reviewed additions; altered or duplicate pieces fail."""
    assert architecture in ('x64','arm64')
    rows=deepcopy(steps)
    preparation=[i for i,row in enumerate(rows) if row.get('id')=='tsf-profile-ready' or row.get('name')==BUILD_NAME]
    assert len(preparation)==1
    prepared=preparation[0];assert rows[prepared]==build_step(architecture)
    ready=[i for i,row in enumerate(rows) if row.get('name')=='한국어 IME의 실제 Windows 기능·사용자 프로필 준비']
    assert len(ready)==1 and ready[0]+1==prepared
    advanced=[i for i,row in enumerate(rows) if row.get('name')=='동일 소스의 고급 편집 입력 준비']
    ui=[i for i,row in enumerate(rows) if row.get('name')==UI_NAME]
    assert len(advanced)==len(ui)==1 and prepared+1==advanced[0]<ui[0]
    assert rows[ui[0]].pop('env',None)==controller_environment(architecture)
    python=[i for i,row in enumerate(rows) if row.get('id')=='tsf-native-python']
    assert len(python)==1 and python[0]<ready[0]
    if architecture=='arm64':
        assert rows[python[0]]==SIDECAR
        rows.pop(prepared);rows.pop(python[0])
    else:
        primary=rows[python[0]]
        assert primary=={'id':'tsf-native-python','uses':PYTHON_ACTION,
                         'with':{'python-version':'3.12','architecture':'x64'}}
        primary.pop('id');rows.pop(prepared)
    return rows
