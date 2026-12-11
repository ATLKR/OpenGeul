"""Resolve real Vite-style directory modules in the existing Node source harness."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]


class HopLoaderResolutionTests(unittest.TestCase):
    def test_upstream_alias_and_relative_directory_use_index_typescript_entry(self):
        node=shutil.which('node')
        self.assertIsNotNone(node, 'The source harness requires the existing Node runtime')
        with tempfile.TemporaryDirectory() as temporary:
            source=Path(temporary)
            modules={
                'third_party/rhwp/rhwp-studio/src/i18n/index.ts':'export const code: number = 7;',
                'apps/studio-host/src/hop-i18n/index.ts':'export const value: number = 11;',
                'entry.mjs':"import {code} from '@upstream/i18n';\nimport {value} from './apps/studio-host/src/hop-i18n';\nconsole.log(JSON.stringify([code,value]));\n",
            }
            for name,value in modules.items():
                path=source/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_text(value)
            result=subprocess.run([node,'--loader',str(ROOT/'tests/hop/loader.mjs'),str(source/'entry.mjs')],
                cwd=source,env={'PATH':str(Path(node).parent),'HOP_SOURCE':str(source)},
                stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
            self.assertEqual(result.returncode,0,'The source harness must resolve the actual directory entry contract')
            self.assertEqual(json.loads(result.stdout),[7,11])


if __name__=='__main__':unittest.main()
