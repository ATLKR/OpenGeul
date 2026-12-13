"""Keep compatibility PDF root Forms in SVG units for PDFium text extraction.

The original normalized svg2pdf API remains available for nested SVG images.
All inputs are pinned before any write; font data and embedding policy are untouched.
SVG vector strokes also retain antialiasing through Chromium's print path.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HELPER = 'scripts/pdf_search_text.py'
CORE = 'third_party/rhwp/'
LIB = CORE + 'vendor/svg2pdf/src/lib.rs'
RENDER = CORE + 'vendor/svg2pdf/src/render/mod.rs'
PDF = CORE + 'src/renderer/pdf.rs'
PATCHES = CORE + 'vendor/svg2pdf/RHWP_PATCHES.md'
SVG = CORE + 'src/renderer/svg.rs'
TEXT = CORE + 'vendor/svg2pdf/src/render/text.rs'
# PDF is pinned after the existing OpenGeul embedding/completeness guards.
RHWP_091_SOURCE_SHA256 = {
    LIB: '520999ca4b7de311bdbcf814f6c545310f76856589645aa2c4c981d9972cca86',
    RENDER: 'ed70f3b6e6f8203d974bb92b3a4512145c26368f3a808ea6436ccbaf4cfd5f0e',
    PDF: 'd62a292ad80f18514e9174e8b824d1ea6770abd513a03f0567172affe19f2377',
    PATCHES: 'dbb13ee392a0ec79275ebaea056019931ee0222f400f99e8202128a2b1e60acc',
    SVG: '2fd6dc376ff97a7cde9ef126a458847282395523c0642d1cee0de07bf3f728ef',
    TEXT: '2a9dcf21e803d327d0ff771a1597b4892e952a54b78aa8f894ab8f263a947d94',
}
PRESERVED_SHA256 = {
    CORE + 'vendor/svg2pdf/LICENSE-APACHE': '62c7a1e35f56406896d7aa7ca52d0cc0d272ac022b5d2796e7d6905db8a3636a',
    CORE + 'vendor/svg2pdf/LICENSE-MIT': '508a77d2e7b51d98adeed32648ad124b7b30241a8e70b2e72c99f92d8e5874d1',
    CORE + 'vendor/svg2pdf/NOTICE': '74544feeaa2083014e5c62c4d3eda0e6dfb77f621310b5b602b074df199dcc20',
    CORE + 'tests/fixtures/fonts/RHWPExactKerningSmoke.LICENSE.md': 'd9f8802d5d5e5bb802041be5bbde1317ee38301c06b2fc9cc37d199eb53f9d64',
}
# Explicit reviewed output bytes, including the existing font-policy guards.
RHWP_091_PATCHED_SHA256 = {
    LIB: '8ed60d863787acd6a5f9fe060b17bcb31d17213aef2ec3de5f1d56bb7bdc2eec',
    RENDER: '9a6584c062b7986937e054c061bb74488a4b8cfd8be7e8d44fdc786ce8be94de',
    PDF: 'f977238341423c0e2d754ee461eba006f40672d1979298d5747d8f685867db39',
    PATCHES: '4a9765c5a806dd3e6e5e573266d7bf4bf4cc703c7072fc1071fcb3cd21b783ef',
    SVG: 'af11b804b9cc8fb82fd25ef06a0c8b52aeba52369f1066fb48c7642ab905508a',
    TEXT: '975437bc272d678997591d39741764080875c9560aad40949ea167f7b9e6b7bf',
}
SOURCE_SHA256 = {'third_party/rhwp/vendor/svg2pdf/src/lib.rs': '520999ca4b7de311bdbcf814f6c545310f76856589645aa2c4c981d9972cca86',
 'third_party/rhwp/vendor/svg2pdf/src/render/mod.rs': 'ed70f3b6e6f8203d974bb92b3a4512145c26368f3a808ea6436ccbaf4cfd5f0e',
 'third_party/rhwp/src/renderer/pdf.rs': 'bc8e266c69c775b6031d2a3db17cfe19fee6c4b9ca449418b38b801d094fd25b',
 'third_party/rhwp/vendor/svg2pdf/RHWP_PATCHES.md': 'dbb13ee392a0ec79275ebaea056019931ee0222f400f99e8202128a2b1e60acc',
 'third_party/rhwp/src/renderer/svg.rs': 'f79dafc8a74810b444ba53f3673c6a6a5e08be04fa03dedc83f0de4533d4c0c3',
 'third_party/rhwp/vendor/svg2pdf/src/render/text.rs': '2a9dcf21e803d327d0ff771a1597b4892e952a54b78aa8f894ab8f263a947d94'}
PATCHED_SHA256 = {'third_party/rhwp/vendor/svg2pdf/src/lib.rs': '8ed60d863787acd6a5f9fe060b17bcb31d17213aef2ec3de5f1d56bb7bdc2eec',
 'third_party/rhwp/vendor/svg2pdf/src/render/mod.rs': '9a6584c062b7986937e054c061bb74488a4b8cfd8be7e8d44fdc786ce8be94de',
 'third_party/rhwp/src/renderer/pdf.rs': 'eb9c3312d82e67958647a12a896b3253fb31a5b8efb6a404d5c2f8db8e9a6c2c',
 'third_party/rhwp/vendor/svg2pdf/RHWP_PATCHES.md': '4a9765c5a806dd3e6e5e573266d7bf4bf4cc703c7072fc1071fcb3cd21b783ef',
 'third_party/rhwp/src/renderer/svg.rs': '2e48761f283cbbc16ee0cef8c04a154c07cf58fb90979870dd4ab4751830951a',
 'third_party/rhwp/vendor/svg2pdf/src/render/text.rs': '975437bc272d678997591d39741764080875c9560aad40949ea167f7b9e6b7bf'}

SOURCE_FILES = tuple((*SOURCE_SHA256, *PRESERVED_SHA256))
RHWP_091_SVG_STROKE_INPUT_SHA256 = '58ac3a5483934f957bc1a49add82f7015da02ca6ebc2c8865608032ec7cdec3a'
SVG_STROKE_INPUT_SHA256 = 'c087714201f24381884984d1cb332228d98f754fd905168a19fb9620ff89fe02'

SVG_CRISP_STROKE_HINT = r'''        if self.axis_stroke_hint_allowed
            && !style.preserve_fractional_position
            && style.dash_pattern.is_none()
        {
            let source = super::render_tree::LineNode::new(x1, y1, x2, y2, style.clone());
            let raster = super::raster_stroke::raster_line_geometry(
                &source,
                [1.0, 0.0, 0.0, 1.0, 0.0, 0.0],
                self.profile,
                width,
            );
            if raster.4 > width {
                // 원본 벡터 좌표·선폭은 그대로 두고 Print의 가는 직교선에만
                // 브라우저의 장치 픽셀 coverage 처리를 요청한다.
                attrs.push_str(" shape-rendering=\"crispEdges\"");
            }
        }
'''
SVG_VECTOR_STROKES = '''        // Preserve vector stroke geometry in SVG. A crispEdges raster hint can
        // discard subpixel strokes when Chromium records this SVG for printing.
        // Canvas/Skia keep their separate device-pixel coverage calculation.
'''

ADDITIVE_API = '''
/// Convert a tree into a root Form retaining its SVG width and height.
///
/// Place this Form with a DPI transform (for example 72/96), rather than a
/// page-width/page-height transform. Keeping glyph bounds in SVG units avoids
/// PDFium pruning small separately positioned text inside a normalized Form.
/// `to_chunk` retains its original normalized 1x1 contract for image embedding.
pub fn to_chunk_with_svg_size(
    tree: &Tree,
    conversion_options: ConversionOptions,
) -> Result<(Chunk, Ref)> {
    let mut chunk = Chunk::new();
    let mut ctx = Context::new(tree, conversion_options)?;
    let x_ref = tree_to_xobject_with_svg_size(tree, &mut chunk, &mut ctx)?;
    ctx.write_global_objects(&mut chunk)?;
    Ok((chunk, x_ref))
}
'''

ROOT_FORM_API = '''pub fn tree_to_xobject(tree: &Tree, chunk: &mut Chunk, ctx: &mut Context) -> Result<Ref> {
    let size = tree.size();
    tree_to_xobject_with_matrix(
        tree, chunk, ctx,
        [1.0 / size.width(), 0.0, 0.0, 1.0 / size.height(), 0.0, 0.0],
    )
}

/// Root page Forms keep their text bounds in SVG units.
pub fn tree_to_xobject_with_svg_size(tree: &Tree, chunk: &mut Chunk, ctx: &mut Context) -> Result<Ref> {
    tree_to_xobject_with_matrix(tree, chunk, ctx, [1.0, 0.0, 0.0, 1.0, 0.0, 0.0])
}

fn tree_to_xobject_with_matrix(
    tree: &Tree, chunk: &mut Chunk, ctx: &mut Context, matrix: [f32; 6],
) -> Result<Ref> {'''

LAYOUT_ADVANCE_API = '''
// A positioned SVG cluster's logical advance can differ from its fallback
// glyph's natural width. Declare that advance without altering glyph outlines,
// matrices, font programs, ToUnicode mappings, or per-character selection boxes.
fn layout_advance_key(
    text: &usvg::Text, units_per_em: u16, gid: u16, transform: Transform,
) -> Option<(u16, u32)> {
    if text.layouted().iter().map(|span| span.positioned_glyphs.len()).sum::<usize>() != 1 {
        return None;
    }
    let payload = text.id().strip_prefix("opengeul-layout-advance-")?;
    let (index, hex) = payload.split_once('-')?;
    if index.is_empty() || !index.bytes().all(|byte| byte.is_ascii_digit()) || hex.len() != 16 {
        return None;
    }
    let advance = f64::from_bits(u64::from_str_radix(hex, 16).ok()?);
    // Complex and rotated clusters retain their established font metrics.
    if !advance.is_finite() || advance <= 0.0 || transform.sx <= 0.0
        || transform.ky.abs() > 0.000001 || transform.kx.abs() > 0.000001 {
        return None;
    }
    let scale = f64::from(transform.sx) * f64::from(units_per_em);
    let width = (advance / scale * 1000.0) as f32;
    (width.is_finite() && width > 0.0).then_some((gid, width.to_bits()))
}

fn layout_font_reference(font: &Font, text: &usvg::Text, gid: u16, transform: Transform) -> Ref {
    layout_advance_key(text, font.units_per_em, gid, transform)
        .and_then(|key| font.layout_advances.get(&key).copied())
        .unwrap_or(font.reference)
}
'''

ALIAS_FONT_WRITER = '''    // Each alias is used only for its one CID at its declared layout advance.
    // Reuse the original embedded font program, descriptor and Unicode map.
    // Distinct advances of the same glyph get distinct dictionary references.
    for (&(old_gid, width), &reference) in &font.layout_advances {
        let alias_cid_ref = alloc.alloc_ref();
        let cid_value = glyph_remapper.get(old_gid).ok_or(SubsetError(font.id))?;
        chunk.type0_font(reference)
            .base_font(Name(base_font_type0.as_bytes()))
            .encoding_predefined(Name(IDENTITY_H.as_bytes()))
            .descendant_font(alias_cid_ref)
            .to_unicode(cmap_ref);
        let mut alias = chunk.cid_font(alias_cid_ref);
        alias.subtype(if is_cff { CidFontType::Type0 } else { CidFontType::Type2 });
        alias.base_font(Name(base_font.as_bytes()));
        alias.system_info(SYSTEM_INFO);
        alias.font_descriptor(descriptor_ref);
        alias.default_width(0.0);
        if !is_cff {
            alias.cid_to_gid_map_predefined(Name(b"Identity"));
        }
        alias.widths().same(cid_value, cid_value, f32::from_bits(width));
        alias.finish();
    }

'''

PROVENANCE = '''

## OpenGeul root page Form geometry

- OpenGeul adds `to_chunk_with_svg_size` for compatibility PDF page roots.
  The existing `to_chunk` 1x1 contract and nested SVG image conversion remain intact.
- Root Forms retain an identity Matrix and the original SVG BBox. rhwp places
  them with the same 72/96 DPI transform; final geometry, clipping, paints,
  font subsets and ToUnicode mappings remain unchanged.
- PDFium removes text objects whose Form-local width is <= 0.01 before applying
  the enclosing page transform. Normalizing an A4 page to 1x1 therefore erased
  ordinary small Latin letters and digits from search/extraction while retaining
  their raster. Keeping root coordinates in SVG units resolves this consumer defect.
- The regression uses upstream's original MIT `RHWPExactKerningSmoke` fixture
  in `tests/opengeul_pdf_policy.rs`. No font binaries or dependencies are added.
- Original LICENSE-APACHE, LICENSE-MIT, NOTICE and fixture license are preserved.

## OpenGeul positioned-cluster font advances

- SVG text clusters carry their existing logical layout advance as a named ID.
  Their original positions, textLength fitting, paints and glyphs are unchanged.
- svg2pdf uses that advance only for single horizontal glyphs, through a CID
  font dictionary alias sharing the same font program, descriptor and ToUnicode.
  Different advances use distinct aliases; unmarked/complex/rotated text retains
  its original metrics. No ActualText or extra invisible text is introduced.
- This prevents PDF consumers inferring spaces from fallback-font width mismatch,
  while preserving the real character bounds used for selection and tail-ink checks.
'''


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _replace(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        raise ValueError('PDF search text patch anchor mismatch')
    return text.replace(old, new, 1)


def preserve_svg_vector_strokes(text: str) -> str:
    # apply() admits the whole original file before calling this pure transform.
    # A repeated transform accepts only the exact reviewed whole-file output.
    current = digest(text.encode('utf-8'))
    if current == PATCHED_SHA256[SVG]:return text
    if current != SVG_STROKE_INPUT_SHA256:
        raise ValueError('SVG stroke reviewed input/output mismatch')
    output = _replace(text, SVG_CRISP_STROKE_HINT, SVG_VECTOR_STROKES)
    if digest(output.encode('utf-8')) != PATCHED_SHA256[SVG]:
        raise ValueError('SVG stroke reviewed output mismatch')
    return output


def patched_texts(texts: dict[str, str]) -> dict[str, str]:
    lib = _replace(texts[LIB],
        'use crate::render::{tree_to_stream, tree_to_xobject};',
        'use crate::render::{tree_to_stream, tree_to_xobject, tree_to_xobject_with_svg_size};')
    if 'pub fn to_chunk_with_svg_size(' in lib:
        raise ValueError('PDF search text API is already present')
    lib += ADDITIVE_API
    render = _replace(texts[RENDER],
        'pub fn tree_to_xobject(tree: &Tree, chunk: &mut Chunk, ctx: &mut Context) -> Result<Ref> {',
        ROOT_FORM_API)
    render = _replace(render,
        '    x_object.matrix([1.0 / bbox.width(), 0.0, 0.0, 1.0 / bbox.height(), 0.0, 0.0]);',
        '    x_object.matrix(matrix);')
    pdf = _replace(texts[PDF], '    svg2pdf::to_chunk(tree, conversion)',
        '    svg2pdf::to_chunk_with_svg_size(tree, conversion)')
    pdf = _replace(pdf,
        '        content.transform([pd.width, 0.0, 0.0, pd.height, 0.0, 0.0]);',
        '''        // Root Forms retain SVG coordinates; apply only the 96 DPI -> 72 pt scale.
        content.transform([0.75, 0.0, 0.0, 0.75, 0.0, 0.0]);''')
    svg = _replace(texts[SVG],
        '''                let common_attrs = match &outline_attrs {
                    Some(stroke) => attrs_for_cluster(cluster_str, "none") + stroke,
                    None => attrs_for_cluster(cluster_str, &color),
                };''',
        '''                let mut common_attrs = match &outline_attrs {
                    Some(stroke) => attrs_for_cluster(cluster_str, "none") + stroke,
                    None => attrs_for_cluster(cluster_str, &color),
                };
                let advance = cluster_advance(*char_idx, cluster_str);
                if advance.is_finite() && advance > 0.0 {
                    common_attrs.push_str(&format!(
                        " id=\\"opengeul-layout-advance-{}-{:016x}\\"",
                        self.output.len(), advance.to_bits(),
                    ));
                }''')
    svg = preserve_svg_vector_strokes(svg)
    text = _replace(texts[TEXT], '    let mut flags = FontFlags::empty();',
        ALIAS_FONT_WRITER + '    let mut flags = FontFlags::empty();')
    text = _replace(text, '    pub face_index: u32,',
        '    pub face_index: u32,\n    pub layout_advances: BTreeMap<(u16, u32), Ref>,')
    text = _replace(text, '                                            face_index,',
        '                                            face_index,\n                                            layout_advances: BTreeMap::new(),')
    text = _replace(text, '                            font.glyph_remapper.remap(g.id.0);',
        '''                            font.glyph_remapper.remap(g.id.0);
                            if let Some(key) = layout_advance_key(t, font.units_per_em, g.id.0, g.outline_transform()) {
                                font.layout_advances.entry(key).or_insert_with(|| allocator.alloc_ref());
                            }''')
    text = _replace(text,
        '''            font_names
                .entry(font.reference)
                .or_insert_with(|| rc.add_font(font.reference));''',
        '''            let reference = layout_font_reference(font, text, glyph.id.0, glyph.outline_transform());
            font_names
                .entry(reference)
                .or_insert_with(|| rc.add_font(reference));''')
    text = _replace(text, '                let name = font_names.get(&font.reference).unwrap();',
        '''                let reference = layout_font_reference(font, text, glyph.id.0, glyph.outline_transform());
                let name = font_names.get(&reference).unwrap();''')
    text += LAYOUT_ADVANCE_API
    return {LIB: lib, RENDER: render, PDF: pdf, PATCHES: texts[PATCHES] + PROVENANCE,
            SVG: svg, TEXT: text}


def apply(source: Path) -> dict:
    inputs = {name: (source/name).read_bytes() for name in SOURCE_SHA256}
    before = {name: digest(data) for name, data in inputs.items()}
    if before != SOURCE_SHA256:
        raise ValueError('PDF search text pinned source mismatch')
    preserved = {name: digest((source/name).read_bytes()) for name in PRESERVED_SHA256}
    if preserved != PRESERVED_SHA256:
        raise ValueError('PDF search text original license mismatch')
    texts = {name: data.decode('utf-8') for name, data in inputs.items()}
    outputs = {name: text.encode('utf-8') for name, text in patched_texts(texts).items()}
    after = {name: digest(data) for name, data in outputs.items()}
    if after != PATCHED_SHA256:
        raise ValueError('PDF search text reviewed output mismatch')
    # All source, license and output checks precede the first mutation.
    for name, data in outputs.items():
        (source/name).write_bytes(data)
    return {'formatVersion': 1, 'helperSha256': digest((ROOT/HELPER).read_bytes()),
            'beforeSha256': before, 'afterSha256': after, 'preservedSha256': preserved}


def validate(proof: dict, preparedFiles: dict, coreSourceFiles: dict, helpers: dict,
             *, successor: dict | None = None) -> None:
    if (not isinstance(proof, dict) or set(proof) != {'formatVersion', 'helperSha256',
            'beforeSha256', 'afterSha256', 'preservedSha256'}
            or type(proof['formatVersion']) is not int or proof['formatVersion'] != 1):
        raise ValueError('Invalid PDF search text source proof')
    if (not isinstance(proof['helperSha256'], str) or len(proof['helperSha256']) != 64
            or proof['helperSha256'] != helpers.get(HELPER)):
        raise ValueError('PDF search text helper mismatch')
    if proof['beforeSha256'] != SOURCE_SHA256 or proof['afterSha256'] != PATCHED_SHA256:
        raise ValueError('PDF search text pinned source proof mismatch')
    if proof['preservedSha256'] != PRESERVED_SHA256:
        raise ValueError('PDF search text original license proof mismatch')
    final_pdf = PATCHED_SHA256[PDF]
    if successor is not None:
        # Only this reviewed successor may consume the exact root-geometry
        # output. Validate real final inventories; never fabricate stage bytes.
        import pdf_font_resolution
        pdf_font_resolution.validate_contract(successor, preparedFiles, helpers)
        if (pdf_font_resolution.INPUT_SOURCE_SHA256.get(PDF) != proof['afterSha256'][PDF]
                or successor['beforeSha256'].get(PDF) != proof['afterSha256'][PDF]):
            raise ValueError('PDF source stage handoff mismatch')
        for name in pdf_font_resolution.SOURCE_FILES:
            if coreSourceFiles.get(name) != preparedFiles.get(name):
                raise ValueError('PDF font resolution complete core source mismatch: ' + name)
        final_pdf = successor['afterSha256'][PDF]
    for name, expected in {**PATCHED_SHA256, **PRESERVED_SHA256}.items():
        if name == PDF:
            expected = final_pdf
        if preparedFiles.get(name) != expected:
            raise ValueError('PDF search text prepared source hash mismatch: ' + name)
        if '/src/' in name and coreSourceFiles.get(name) != expected:
            raise ValueError('PDF search text complete source hash mismatch: ' + name)
