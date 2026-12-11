"""Independent source-derived frames for legacy, preview, and native insertion.

The old 0.8.7 generic frame truncates to2712x2440HU. The 0.9.1 Latin
Modern preview frame is2900x2367HU and remains unchanged in0.9.2.
The 0.9.2 insert command instead selects produced_frame for an explicit
HYhwpEQ/Equation Version60. Its independent 75HU advance grid, script
scale, operator spacing and font-frame table yield3165x2250HU at BaseUnit1000.
No saved browser output supplies these expectations; no font program is read.

Pinned c5208776a4d6c53eb228ad240a5253f79934eb19 source references:
https://github.com/edwardkim/rhwp/blob/c5208776a4d6c53eb228ad240a5253f79934eb19/src/document_core/commands/object_ops/equation.rs
https://github.com/edwardkim/rhwp/blob/c5208776a4d6c53eb228ad240a5253f79934eb19/src/renderer/equation/produced_frame.rs
https://github.com/edwardkim/rhwp/blob/c5208776a4d6c53eb228ad240a5253f79934eb19/src/renderer/equation/hancom_glyphs.rs
https://github.com/edwardkim/rhwp/blob/c5208776a4d6c53eb228ad240a5253f79934eb19/src/renderer/equation/layout/source_glyph_runs.rs
https://github.com/edwardkim/rhwp/blob/c5208776a4d6c53eb228ad240a5253f79934eb19/src/renderer/equation/layout/source_font_symbol.rs
https://github.com/edwardkim/rhwp/blob/c5208776a4d6c53eb228ad240a5253f79934eb19/src/renderer/equation/layout/symbol_spacing.rs
https://github.com/edwardkim/rhwp/blob/c5208776a4d6c53eb228ad240a5253f79934eb19/src/renderer/equation/font_frame_metrics.rs
These tests execute the real checkpoint oracle with authored metadata only.
They do not perform browser input, prove paint, or replace the full UI cases.
"""
import ast
import copy
from fractions import Fraction as F
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'e2e'))
from advanced_edit_oracle import assert_equation

NEW_CORE='c5208776a4d6c53eb228ad240a5253f79934eb19'

def generic_frames():
    # One-letter base, one superscript digit, plus, one-over-two fraction.
    old_width=F(55,100)*F(105,100)+F(55,100)*F(7,10)+F(1,2)+F(15,100)*2+F(55,100)+F(2,10)*2
    old_height=(1+F(2,10))*2+F(4,100)
    # Read from source glyph advances / actual font hmtx and MATH tables.
    x,plus,digit,scale=F(572,1000),F(778,1000),F(500,1000),F(70,100)
    baseline,axis,rule,gap=F(4,5),F(250,1000),F(40,1000),F(120,1000)
    numerator_shift=max(F(677,1000),axis+rule/2+gap+1-baseline)
    denominator_shift=max(F(686,1000),rule/2+gap+baseline-axis)
    ascent=max(numerator_shift+baseline,baseline-denominator_shift,axis+rule/2)
    descent=max(1-baseline-numerator_shift,denominator_shift+1-baseline,rule/2-axis,F(0))
    width=x+digit*scale+plus+F(15,100)*2+digit+F(2,10)*2
    # The 1em x and .7em superscript occupy less than the fraction ascent/descent.
    sup_shift=max(F(363,1000),scale*(1-baseline)+F(108,1000))
    sup_ascent=max(baseline,scale*baseline+sup_shift)
    sup_descent=max(1-baseline,scale*(1-baseline)-sup_shift)
    height=max(ascent,sup_ascent)+max(descent,sup_descent)
    return tuple(int(v*1000) for v in (old_width,old_height)),tuple(int(v*1000) for v in (width,height))


def declared_frames():
    # HYhwpEQ/Version60 insertion selects produced_frame and Hancom glyph runs.
    # At96dpi the even-pixel grid is75HU/pixel; use positive half-up rounding.
    def rounded(value):
        value+=F(1,2)
        return value.numerator//value.denominator
    def glyph(advance,pixels):
        return rounded(F(advance,1024)*pixels)*75
    base=1000
    pixels=2*rounded(F(base,150))
    superscript_pixels=2*rounded(F(base*68,100*150))
    x=glyph(585,pixels)
    superscript=glyph(512,superscript_pixels)
    plus=glyph(795,pixels)
    before_plus=max(F(14,100)*base,F(20,100)*base)
    after_plus=F(14,100)*base
    fraction=glyph(512,pixels)+2*F(25,100)*base
    width=x+superscript+plus+before_plus+after_plus+fraction
    # Fraction table2250/66 dominates the975/86 line and1163/89 superscript.
    frames=((975,F(86,100)),(1163,F(89,100)),(2250,F(66,100)))
    ascent=max(height*baseline for height,baseline in frames)
    descent=max(height*(1-baseline)for height,baseline in frames)
    return generic_frames()[0],(int(width),int(ascent+descent))


def authored_result(size):
    return dict(tables={},fields=[],notes=[],headers=[],footers=[],shapes=[],
        body='EQUATION-BODY',paragraphs={'s0/body':['EQUATION-BODY','']},
        equations=[dict(script='x^2 + {1} over {2}',size=size,owner='s0/body',
            anchor={'treatAsChar':'1'},reference=(1,0),base_unit=1000)])

class CheckpointReached(Exception):pass

def live_checkpoint_accepts(result):
    # Load the actual method without booting Playwright. Only public input at the
    # boundary is inert; its real checkpoint lambda and real oracle are executed.
    source=ROOT/'e2e/advanced_edit_cases.py'
    tree=ast.parse(source.read_text())
    cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='AdvancedEditCases')
    method=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='test_advanced_equation_chord_doubleclick_history_reopen')
    namespace={'assert_equation':assert_equation,'edit':lambda *args:None}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[method],type_ignores=[])),str(source),'exec'),namespace)
    def checkpoint(label,oracle,**declarations):
        if label!='inserted':raise AssertionError('Unexpected first checkpoint')
        oracle(result);raise CheckpointReached
    target=SimpleNamespace(page=SimpleNamespace(keyboard=SimpleNamespace(press=lambda *args:None)),
        advanced_owned=lambda:None,advanced_eq_dialog=lambda *args:None,advanced_check=checkpoint)
    try:namespace[method.name](target)
    except CheckpointReached:return True
    except ValueError:return False
    raise AssertionError('Live first checkpoint was not reached')

class EquationSourceGeometryTests(unittest.TestCase):
    def test_reference_is_bound_to_the_current_reviewed_source_pin(self):
        pin=json.loads((ROOT/'config/upstream.lock.json').read_text())['rhwp']
        self.assertEqual((pin['version'],pin['commit']),('0.9.2',NEW_CORE))

    def test_old_and_new_declared_metrics_are_independently_exact(self):
        self.assertEqual(generic_frames(),((2712,2440),(2900,2367)))
        self.assertEqual(declared_frames(),((2712,2440),(3165,2250)))

    def test_new_live_insertion_accepts_only_the_new_source_frame(self):
        self.assertTrue(live_checkpoint_accepts(authored_result(declared_frames()[1])))

    def test_generic_preview_frame_is_not_a_second_allowed_new_insertion_frame(self):
        self.assertFalse(live_checkpoint_accepts(authored_result(generic_frames()[1])))

    def test_legacy_frame_is_not_a_second_allowed_new_insertion_frame(self):
        self.assertFalse(live_checkpoint_accepts(authored_result(declared_frames()[0])))

    def test_one_hwpunit_in_either_direction_still_fails(self):
        width,height=declared_frames()[1]
        for size in ((width-1,height),(width+1,height),(width,height-1),(width,height+1)):
            with self.subTest(size=size):self.assertFalse(live_checkpoint_accepts(authored_result(size)))

    def test_new_frame_cannot_hide_wrong_baseunit_anchor_owner_or_script(self):
        source=authored_result(declared_frames()[1])
        changes=[dict(base_unit=999),dict(reference=(0,13)),dict(owner='s0/body/t0/r0c0'),
            dict(anchor={'treatAsChar':'0'}),dict(script='x^9')]
        for change in changes:
            value=copy.deepcopy(source);value['equations'][0].update(change)
            with self.subTest(fields=tuple(change)):self.assertFalse(live_checkpoint_accepts(value))

    def test_imported_legacy_oracle_default_is_unchanged(self):
        assert_equation(authored_result(declared_frames()[0]),'x^2 + {1} over {2}',body=('EQUATION-BODY',),anchor=(1,0))
        with self.assertRaisesRegex(ValueError,'geometry'):
            assert_equation(authored_result(declared_frames()[1]),'x^2 + {1} over {2}',body=('EQUATION-BODY',),anchor=(1,0))

if __name__=='__main__':unittest.main()
