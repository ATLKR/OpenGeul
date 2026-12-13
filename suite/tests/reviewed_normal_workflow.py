"""Normalize only reviewed dependency and reader edits for the historical oracle.

Actual workflow readers and source receipts keep their original, current bytes.
Any other edit remains visible to the independent original-job SHA256 check.
"""

CURRENT_NORMAL_IF = ("    if: github.event.repository.private == false && "
    "(github.ref != 'refs/heads/work/opengeul-office-native-writer-observer')\n")
EXACT_SDK_SETUP = ("    - uses: actions/setup-dotnet@0f4a354dd5547a28c70b7853dbd95d5b67886e73\n"
    "      with:\n"
    "        dotnet-version: '10.0.404'\n"
    "        skip-lts-prepass: true\n"
    "        architecture: ${{ matrix.architecture }}\n")
EXACT_SDK_VERIFY = (
    "        $sdkHost = (Get-Command dotnet.exe -CommandType Application -ErrorAction Stop).Source\n"
    "        python -c \"from pathlib import Path; import sys; from suite.payload import _pe; _pe(Path(sys.argv[1]), architecture=sys.argv[2])\" $sdkHost '${{ matrix.architecture }}'\n"
    "        if ($LASTEXITCODE -ne 0) { throw 'Suite SDK host architecture mismatch.' }\n"
    "        $sdkVersion = & $sdkHost --version\n"
    "        if ($LASTEXITCODE -ne 0 -or $sdkVersion -isnot [string] -or $sdkVersion -cne '10.0.404') { throw 'Suite SDK version mismatch.' }\n"
    "        Write-Host \"Verified native Suite SDK $sdkVersion (${{ matrix.architecture }}).\"\n")


def _without_native_sdk_reuse(text):
    """Reconstruct the pinned setup before local SDK reuse for historical hashes."""
    choice = "        check-latest: false\n"
    selected = EXACT_SDK_SETUP.replace("        architecture:", choice + "        architecture:")
    pdf = ("    - name: 독립 PDF 검증 도구의 고정 해시 확인·설치\n"
           "      shell: pwsh\n"
           "      run: |\n")
    command = "        python -m pip install --require-hashes --only-binary=:all: -r suite/config/pdf-e2e-requirements.txt\n"
    current = selected + pdf + EXACT_SDK_VERIFY + command
    if any(text.count(part) != 1 for part in (choice, selected, EXACT_SDK_VERIFY, current)):
        raise ValueError('Reviewed native SDK setup or host verification differs')
    return text.replace(current, EXACT_SDK_SETUP + pdf + command, 1)


CURRENT_PILLOW_INSTALL = "        python -m pip install Pillow==13.0.0\n"
EXACT_YAML_SETUP = ("        python -m pip install PyYAML==6.0.3\n"
    "        if ($LASTEXITCODE -ne 0) { throw 'Pinned YAML workflow tooling installation failed.' }\n")
EXACT_UI_READINESS_INSTALL = (
    '    - name: 실제 한국어 IME와 네이티브 UI 검사 준비\n'
    '      shell: pwsh\n'
    '      run: |\n'
    '        python -m pip install pywinauto==0.6.9 comtypes==1.5.0\n'
    "        if ($LASTEXITCODE -ne 0) { throw 'Native UI test prerequisites failed.' }\n")
EXACT_READER_CONSOLE_INSTALL = (
    "        if ($env:OPENGEUL_SUITE_RUN_MODE -ceq 'reader-console-diagnostic') {\n"
    '          python -m pip install pywinauto==0.6.9 comtypes==1.5.0\n'
    "          if ($LASTEXITCODE -ne 0) { throw 'Native UI test prerequisites failed.' }\n"
    '        }\n')

# These are exact source-only reader deltas, not a generic legacy fallback.
# Each prologue must remain adjacent to its one original command. Missing,
# duplicate or modified current routes cannot be treated as historical support.
EXACT_CALC_READER_SETUP = (
    "        $sourceReaderArgs = @()\n"
    "        if ($env:OPENGEUL_SUITE_RUN_MODE -ceq 'acceptance') {\n"
    "          if ($env:SUITE_RUNTIME_FORMAT -ceq 'source-built-zip') {\n"
    "            if ('${{ matrix.architecture }}' -cnotin @('x64', 'arm64')) { throw 'Unsupported source reader architecture.' }\n"
    "            $sourceReaderArgs = @('--source-qualified-reader', '${{ matrix.architecture }}')\n"
    "          } elseif ($env:SUITE_RUNTIME_FORMAT -cne 'msi') {\n"
    "            throw 'Unsupported Suite runtime format for the model reader.'\n"
    "          }\n"
    "        }\n")
EXACT_IME_READER_SETUP = (
    "        $sourceReaderArgs = @()\n"
    "        if ($env:SUITE_RUNTIME_FORMAT -ceq 'source-built-zip') {\n"
    "          if ('${{ matrix.architecture }}' -cnotin @('x64', 'arm64')) { throw 'Unsupported source reader architecture.' }\n"
    "          $sourceReaderArgs = @('--source-qualified-reader', '${{ matrix.architecture }}')\n"
    "        } elseif ($env:SUITE_RUNTIME_FORMAT -cne 'msi') {\n"
    "          throw 'Unsupported Suite runtime format for the model reader.'\n"
    "        }\n")
REVIEWED_READER_COMMANDS = (
    (EXACT_CALC_READER_SETUP,
     '        python suite/e2e/calc_save_smoke.py --suite $env:SUITE_PACKAGE --fixtures .work/suite-engine/fixtures --output .work/suite-calc-save'),
    (EXACT_CALC_READER_SETUP,
     '        python suite/e2e/calc_close_probe.py --suite $env:SUITE_PACKAGE --fixtures .work/suite-engine/fixtures --output .work/suite-calc-close'),
    (EXACT_IME_READER_SETUP,
     '        python suite/e2e/korean_ime_smoke.py --suite $env:SUITE_PACKAGE --fixtures .work/suite-engine/fixtures --readiness .work/suite-korean-readiness/readiness.json --output .work/suite-korean-ime'),
)


# One exact reviewed Writer failure-observation route; no legacy fallback.
EXACT_WRITER_SAME_ROOT_SETUP = (
    '        $writerSameRootArgs = @()\n'
    "        if ($env:OPENGEUL_SUITE_RUN_MODE -ceq 'acceptance' -and\n"
    "            $env:GITHUB_ACTIONS -ceq 'true' -and\n"
    "            $env:RUNNER_ENVIRONMENT -ceq 'github-hosted' -and\n"
    "            $env:RUNNER_OS -ceq 'Windows' -and\n"
    "            (('${{ matrix.architecture }}' -ceq 'arm64' -and $env:RUNNER_ARCH -ceq 'ARM64') -or ('${{ matrix.architecture }}' -ceq 'x64' -and $env:RUNNER_ARCH -ceq 'X64')) -and\n"
    "            $env:GITHUB_REPOSITORY -ceq 'ATLKR/OpenGeul' -and\n"
    "            $env:GITHUB_EVENT_NAME -ceq 'push' -and\n"
    "            $env:GITHUB_JOB -ceq 'windows-suite' -and\n"
    "            $env:GITHUB_REF -ceq 'refs/heads/work/opengeul-office-arm64' -and\n"
    "            $env:GITHUB_WORKFLOW_REF -ceq 'ATLKR/OpenGeul/.github/workflows/office-suite.yml@refs/heads/work/opengeul-office-arm64' -and\n"
    "            $env:GITHUB_RUN_ATTEMPT -ceq '1' -and\n"
    "            $env:GITHUB_ACTOR -ceq 'ATLKR' -and\n"
    "            $env:GITHUB_ACTOR_ID -ceq '65988341' -and\n"
    "            $env:GITHUB_SHA -cmatch '\\A[0-9a-f]{40}\\z' -and\n"
    '            $env:GITHUB_WORKFLOW_SHA -ceq $env:GITHUB_SHA -and\n'
    "            $env:GITHUB_RUN_ID -cmatch '\\A[1-9][0-9]{0,19}\\z' -and\n"
    '            "${{ github.event.repository.full_name == \'ATLKR/OpenGeul\' && github.event.repository.private == false && github.event.repository.id > 0 && github.event.sender.login == \'ATLKR\' && github.event.sender.id == 65988341 && github.event.sender.type == \'User\' && github.event.ref == \'refs/heads/work/opengeul-office-arm64\' && github.event.deleted == false && github.event.after == github.sha }}" -ceq \'true\') {\n'
    "          $writerSameRootArgs = @('--writer-same-root-diagnostic', '${{ matrix.architecture }}')\n"
    '        }\n'
)
WRITER_SAME_ROOT_COMMAND = '        python suite/e2e/korean_ui_smoke.py --suite $env:SUITE_PACKAGE --fixtures .work/suite-engine/fixtures --output .work/suite-korean-ui'


def original_normal_oracle_text(normal):
    if type(normal) is not str:
        raise ValueError('Historical normal-job oracle requires text')
    normal = _without_native_sdk_reuse(normal)
    normal = _without_factory_failure_menu_observation(normal)
    normal = _without_engine_summary_artifacts(normal)
    if 'engine-branding-control' in normal:
        normal = _without_engine_branding_control(normal)
    normal = _without_bundled_clang_probe(normal)
    changes = ((CURRENT_NORMAL_IF, '    if: github.event.repository.private == false\n'),
        (EXACT_SDK_SETUP, ''),
        (CURRENT_PILLOW_INSTALL, '        python -m pip install Pillow==12.3.0\n'),
        (EXACT_YAML_SETUP, ''),
        (EXACT_UI_READINESS_INSTALL, EXACT_UI_READINESS_INSTALL.replace(' comtypes==1.5.0', '', 1)),
        (EXACT_READER_CONSOLE_INSTALL, EXACT_READER_CONSOLE_INSTALL.replace(' comtypes==1.5.0', '', 1)))
    for before, after in changes:
        if normal.count(before) != 1:
            raise ValueError('Reviewed normal-job dependency delta differs')
        normal = normal.replace(before, after, 1)
    for setup, command in REVIEWED_READER_COMMANDS:
        before = setup + command + ' @sourceReaderArgs\n'
        if normal.count(before) != 1:
            raise ValueError('Reviewed normal-job source-reader delta differs')
        normal = normal.replace(before, command + '\n', 1)
    before = EXACT_WRITER_SAME_ROOT_SETUP + WRITER_SAME_ROOT_COMMAND + ' @writerSameRootArgs\n'
    if normal.count(before) != 1:
        raise ValueError('Reviewed normal-job Writer failure-observation delta differs')
    normal = normal.replace(before, WRITER_SAME_ROOT_COMMAND + '\n', 1)
    return normal


FACTORY_MENU_OBSERVATION_START = '    - name: ARM64 엔진 생성 실패 뒤 독립 빈 문서 메뉴 관측 (수용 아님)\n'
FACTORY_MENU_OBSERVATION_BEFORE = '    - name: Preserve only the closed ARM service boundary receipt\n'
FACTORY_MENU_OBSERVATION_SHA256 = '2572ffc3a3c579b8c6eb76e89ce547055b583e54172ccedd491b19a79141cc3b'


def _without_factory_failure_menu_observation(normal):
    """Remove only two exact diagnostic steps; every original gate byte stays."""
    import hashlib
    if type(normal) is not str:
        raise ValueError('Normal workflow text required')
    normal = _without_direct_factory_control(normal)
    if FACTORY_MENU_OBSERVATION_START not in normal:
        return normal
    if normal.count(FACTORY_MENU_OBSERVATION_START) != 1 or normal.count(FACTORY_MENU_OBSERVATION_BEFORE) != 1:
        raise ValueError('Independent blank-menu observation position differs')
    start = normal.index(FACTORY_MENU_OBSERVATION_START)
    prefix, block = normal[:start], normal[start:]
    if (not prefix.endswith('\n\n') or prefix.count(ENGINE_SERVICE_INIT_START) != 1 or
            prefix.rfind('    - name:') != prefix.index(FACTORY_MENU_OBSERVATION_BEFORE) or
            hashlib.sha256(prefix[prefix.index(ENGINE_SERVICE_INIT_START):-1].encode()).hexdigest() != ENGINE_SERVICE_INIT_SHA256 or
            block.count('    - name:') != 2 or
            hashlib.sha256(block.encode()).hexdigest() != FACTORY_MENU_OBSERVATION_SHA256):
        raise ValueError('Independent blank-menu observation exact bytes differ')
    return prefix[:-1]


# One exact reviewed read-only probe block; no production or broad-name fallback.
BUNDLED_CLANG_PROBE_START = '    - name: Observe the selected VS bundled Clang pair without changing acceptance\n'
BUNDLED_CLANG_PROBE_AFTER = '    - name: 모든 검증을 통과한 Suite 개발 패키지 전달\n'
BUNDLED_CLANG_PROBE_SHA256 = '51775e3521c251a614b1cf6ff47e1163e0cabab6dfcba31207b27407203d12aa'


def _without_bundled_clang_probe(normal):
    import hashlib
    if BUNDLED_CLANG_PROBE_START not in normal:
        return normal
    if normal.count(BUNDLED_CLANG_PROBE_START) != 1 or normal.count(BUNDLED_CLANG_PROBE_AFTER) != 1:
        raise ValueError('Reviewed bundled Clang observation delta differs')
    start = normal.index(BUNDLED_CLANG_PROBE_START)
    if normal.rfind('    - name:', 0, start) != normal.index(BUNDLED_CLANG_PROBE_AFTER):
        raise ValueError('Reviewed bundled Clang observation must follow the final original step')
    block = normal[start:]
    if (hashlib.sha256(block.encode('utf-8')).hexdigest() != BUNDLED_CLANG_PROBE_SHA256 or
            block.count('    - name:') != 3):
        raise ValueError('Reviewed bundled Clang observation delta differs')
    return normal[:start]


ENGINE_BRANDING_CONTROL_START = '    - name: Prepare exact ARM engine branding controls\n'
ENGINE_BRANDING_CONTROL_SHA256 = '883eb5dcaa3a72ac84152a0b759bb7d02e200f4219e6230b38338aa5f1866594'


def _without_engine_branding_control(normal):
    import hashlib
    if type(normal) is str and 'engine-stock-control' in normal:
        normal = _without_engine_stock_control(normal)
    if type(normal) is not str or normal.count(ENGINE_BRANDING_CONTROL_START) != 1:
        raise ValueError('Exactly one reviewed ARM branding control tail is required')
    start = normal.index(ENGINE_BRANDING_CONTROL_START)
    block = normal[start:]
    prefix = normal[:start]
    upload = '    - name: Preserve only the closed bundled Clang numeric observation\n'
    if (not prefix.endswith('\n\n') or prefix.count(BUNDLED_CLANG_PROBE_START) != 1
            or prefix.count(upload) != 1 or prefix.rfind('    - name:') != prefix.index(upload)
            or hashlib.sha256(prefix[prefix.index(BUNDLED_CLANG_PROBE_START):-1].encode()).hexdigest()
               != BUNDLED_CLANG_PROBE_SHA256
            or block.count('    - name:') != 7
            or hashlib.sha256(block.encode()).hexdigest() != ENGINE_BRANDING_CONTROL_SHA256):
        raise ValueError('Reviewed ARM branding control position or exact bytes differ')
    return prefix[:-1]


ENGINE_STOCK_CONTROL_START = '    - name: Prepare exact ARM stock engine control\n'
ENGINE_STOCK_CONTROL_SHA256 = 'ed3c6f203b2a494086f8a6f4957d59d3ebc7079f1e1fb7f9684f1f800d51287b'
ENGINE_SERVICE_INIT_START = '    - name: Observe contained ARM service boundaries without qualifying acceptance\n'
ENGINE_SERVICE_INIT_SHA256 = '8b973fd38a5cca59a39283a15b40018f9fdb89ffbfb666055eaf8f92bb3eeb5a'


def _without_engine_service_init(normal):
    """Remove only the sealed three-step diagnostic after the unchanged stock tail."""
    import hashlib
    normal = _without_factory_failure_menu_observation(normal)
    if type(normal) is not str or normal.count(ENGINE_SERVICE_INIT_START) != 1:
        raise ValueError('Exactly one reviewed ARM service-init tail is required')
    start = normal.index(ENGINE_SERVICE_INIT_START)
    prefix, block = normal[:start], normal[start:]
    upload = '    - name: Preserve only the closed ARM stock diagnostic receipt\n'
    if (not prefix.endswith('\n\n') or prefix.count(ENGINE_STOCK_CONTROL_START) != 1
            or prefix.count(upload) != 1 or prefix.rfind('    - name:') != prefix.index(upload)
            or hashlib.sha256(prefix[prefix.index(ENGINE_STOCK_CONTROL_START):-1].encode()).hexdigest()
               != ENGINE_STOCK_CONTROL_SHA256
            or block.count('    - name:') != 3
            or hashlib.sha256(block.encode()).hexdigest() != ENGINE_SERVICE_INIT_SHA256):
        raise ValueError('Reviewed ARM service-init position or exact bytes differ')
    return prefix[:-1]


def _without_engine_stock_control(normal):
    """Remove only the sealed five-step stock tail after the unchanged B/U tail."""
    import hashlib
    if type(normal) is str and 'engine-service-init' in normal:
        normal = _without_engine_service_init(normal)
    if type(normal) is not str or normal.count(ENGINE_STOCK_CONTROL_START) != 1:
        raise ValueError('Exactly one reviewed ARM stock control tail is required')
    start = normal.index(ENGINE_STOCK_CONTROL_START)
    prefix, block = normal[:start], normal[start:]
    upload = '    - name: Preserve only the closed ARM branding diagnostic receipt\n'
    if (not prefix.endswith('\n\n') or prefix.count(ENGINE_BRANDING_CONTROL_START) != 1
            or prefix.count(upload) != 1 or prefix.rfind('    - name:') != prefix.index(upload)
            or hashlib.sha256(prefix[prefix.index(ENGINE_BRANDING_CONTROL_START):-1].encode()).hexdigest()
               != ENGINE_BRANDING_CONTROL_SHA256
            or block.count('    - name:') != 5
            or hashlib.sha256(block.encode()).hexdigest() != ENGINE_STOCK_CONTROL_SHA256):
        raise ValueError('Reviewed ARM stock control position or exact bytes differ')
    return prefix[:-1]


# Exact supplemental metadata-only collection; all original job bytes remain.
ENGINE_SUMMARY_FIRST_BLOCK = '    - name: Validate first closed engine failure summary\n      id: engine-summary-first-validation\n      if: "always() && steps.build.outcome == \'success\' && (steps.fixtures.outcome == \'success\' || steps.fixtures.outcome == \'failure\' || steps.fixtures.outcome == \'cancelled\')"\n      shell: pwsh\n      run: |\n        python -B suite/scripts/publish-engine-failure-summary.py --ordinal 1 --architecture \'${{ matrix.architecture }}\'\n        if ($LASTEXITCODE -ne 0) { throw \'Closed supplemental engine summary was not collected.\' }\n    - name: Upload first closed engine failure summary\n      id: engine-summary-first-evidence\n      if: "always() && steps.engine-summary-first-validation.outcome == \'success\'"\n      uses: actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02\n      with:\n        name: opengeul-suite-engine-summary-first-${{ matrix.architecture }}-${{ github.run_id }}-${{ github.run_attempt }}\n        path: .work/suite-engine-summary-first/\n        retention-days: 1\n        if-no-files-found: error\n'
ENGINE_SUMMARY_REPEATED_BLOCK = '    - name: Validate repeated closed engine failure summary\n      id: engine-summary-repeated-validation\n      if: "always() && steps.build.outcome == \'success\' && (steps.engine-repeat.outcome == \'success\' || steps.engine-repeat.outcome == \'failure\' || steps.engine-repeat.outcome == \'cancelled\')"\n      shell: pwsh\n      run: |\n        python -B suite/scripts/publish-engine-failure-summary.py --ordinal 2 --architecture \'${{ matrix.architecture }}\'\n        if ($LASTEXITCODE -ne 0) { throw \'Closed supplemental engine summary was not collected.\' }\n    - name: Upload repeated closed engine failure summary\n      id: engine-summary-repeated-evidence\n      if: "always() && steps.engine-summary-repeated-validation.outcome == \'success\'"\n      uses: actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02\n      with:\n        name: opengeul-suite-engine-summary-repeated-${{ matrix.architecture }}-${{ github.run_id }}-${{ github.run_attempt }}\n        path: .work/suite-engine-summary-repeated/\n        retention-days: 1\n        if-no-files-found: error\n'
ENGINE_SUMMARY_FIRST_BEFORE = '      id: fixtures\n      if: "!cancelled() && steps.build.outcome == \'success\' && env.OPENGEUL_SUITE_RUN_MODE != \'reader-console-diagnostic\'"\n'
ENGINE_SUMMARY_FIRST_AFTER = '    - name: 여섯 모듈 native 메뉴·키보드·포커스 실제 검증\n'
ENGINE_SUMMARY_REPEATED_BEFORE = '      if: "env.OPENGEUL_SUITE_RUN_MODE == \'acceptance\' && (!cancelled() && steps.build.outcome == \'success\')"\n'
ENGINE_SUMMARY_REPEATED_AFTER = '    - name: 모든 네이티브 진단 보존·해시와 크래시 부재 확인\n'
ENGINE_SUMMARY_REPEAT_NAME = '    - name: 새 문서 집합으로 전체 UI·E2E를 두 번째 독립 실행\n'


def _without_engine_summary_artifacts(normal):
    signals=('engine-summary-first-', 'engine-summary-repeated-', '      id: engine-repeat\n',
             'suite/scripts/publish-engine-failure-summary.py')
    if not any(value in normal for value in signals):return normal
    for block,before,after in ((ENGINE_SUMMARY_FIRST_BLOCK,ENGINE_SUMMARY_FIRST_BEFORE,ENGINE_SUMMARY_FIRST_AFTER),
                               (ENGINE_SUMMARY_REPEATED_BLOCK,ENGINE_SUMMARY_REPEATED_BEFORE,ENGINE_SUMMARY_REPEATED_AFTER)):
        if normal.count(block)!=1 or normal.count(before+block+after)!=1:
            raise ValueError('Reviewed supplemental summary delta differs')
    tagged=ENGINE_SUMMARY_REPEAT_NAME+'      id: engine-repeat\n'
    if normal.count(tagged)!=1 or normal.count('      id: engine-repeat\n')!=1:
        raise ValueError('Reviewed repeated engine step identity differs')
    normal=normal.replace(ENGINE_SUMMARY_FIRST_BLOCK,'',1).replace(ENGINE_SUMMARY_REPEATED_BLOCK,'',1)
    return normal.replace(tagged,ENGINE_SUMMARY_REPEAT_NAME,1)


DIRECT_FACTORY_CONTROL_START = '    - name: Observe original ARM factory RPC after failed acceptance (diagnostic only)\n'
DIRECT_FACTORY_CONTROL_BEFORE = '    - name: 독립 ARM64 빈 문서 메뉴 관측 기록 (수용 아님)\n'
DIRECT_FACTORY_CONTROL_SHA256 = 'a9cf5f4c741a2aaaace926748440205d80bf563429126ea6e0d635aa8815ef9d'


def _without_direct_factory_control(normal):
    """Remove only the exact two-step factory diagnostic after the sealed menu tail."""
    import hashlib
    if type(normal) is not str:
        raise ValueError('Normal workflow text required')
    signals = (DIRECT_FACTORY_CONTROL_START, '      id: arm-direct-factory-control',
               'suite/e2e/engine_factory_control.py', '.work/suite-engine-factory-direct')
    if not any(value in normal for value in signals):
        return normal
    if (normal.count(DIRECT_FACTORY_CONTROL_START) != 1 or
            normal.count(DIRECT_FACTORY_CONTROL_BEFORE) != 1 or
            normal.count(FACTORY_MENU_OBSERVATION_START) != 1):
        raise ValueError('Independent direct-factory observation exact bytes differ')
    start = normal.index(DIRECT_FACTORY_CONTROL_START)
    prefix, block = normal[:start], normal[start:]
    # Undo only the adjacent Writer model path before verifying both older tails.
    model_line = '          .work/suite-engine-factory-direct/runtime-public/writer-model.numeric.json\n'
    writer_line = '          .work/suite-engine-factory-direct/runtime-public/writer-file.numeric.json\n'
    if normal.count(model_line) != 1 or writer_line + model_line not in block:
        raise ValueError('Independent Writer model receipt path differs')
    block = block.replace(model_line, '', 1)
    # The single supplemental path is removed before checking the complete V1 block.
    file_line = '          .work/suite-engine-factory-direct/runtime-public/writer-file.numeric.json\n'
    if block.count(file_line) != 1 or hashlib.sha256(block.encode()).hexdigest() != 'b9a57529e905a2761a6a055db7383db994cc2372f72eb5611885c4fc5ae478b7':
        raise ValueError('Independent direct-factory observation exact bytes differ')
    block = block.replace(file_line, '', 1)
    if (not prefix.endswith('\n\n') or
            prefix.rfind('    - name:') != prefix.index(DIRECT_FACTORY_CONTROL_BEFORE) or
            hashlib.sha256(prefix[prefix.index(FACTORY_MENU_OBSERVATION_START):-1].encode()).hexdigest() != FACTORY_MENU_OBSERVATION_SHA256 or
            block.count('    - name:') != 2 or
            hashlib.sha256(block.encode()).hexdigest() != DIRECT_FACTORY_CONTROL_SHA256):
        raise ValueError('Independent direct-factory observation exact bytes differ')
    return prefix[:-1]
