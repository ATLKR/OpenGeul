"""Fail-closed preparation policy for independent HWPX expected persistence."""
from pathlib import Path
import ast,copy,hashlib,os,subprocess,sys,tempfile,unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import hwpx_persistence_verification as policy
import stored_lineseg_origin
class PersistencePreparationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.source=Path(self.temp.name)
        self.before={};self.after={}
        for name in policy.SOURCE_FILES:
            if name in policy.REPLACEMENTS:
                parts=[];generated=[]
                for old,new in policy.REPLACEMENTS[name]:
                    if not any(old in prior for prior in generated):parts.append(old)
                    generated.append(new)
                value='\n'.join(parts).encode()
            elif name.endswith('/section.rs'):value=policy.OWNER_POLICY.encode()+b'\n'
            else:value=b'// owned isolated dependency\n'
            self.before[name]=value;after=value
            for old,new in policy.REPLACEMENTS.get(name,()):after=after.replace(old.encode(),new.encode())
            self.after[name]=after;path=self.source/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(value)
        self.before_map={n:hashlib.sha256(v).hexdigest() for n,v in self.before.items()};self.after_map={n:hashlib.sha256(v).hexdigest() for n,v in self.after.items()}
        for name,value in [('INPUT_SOURCE_SHA256',self.before_map),('OUTPUT_SOURCE_SHA256',self.after_map)]:
            c=patch.object(policy,name,value);c.start();self.addCleanup(c.stop)
        self.helpers={policy.HELPER:policy.sha(ROOT/policy.HELPER)}
    def test_exact_product_source_dependencies_and_proof(self):
        result=policy.apply(self.source);self.assertEqual(result,{'beforeSha256':self.before_map,'afterSha256':self.after_map,'helperSha256':self.helpers[policy.HELPER]});policy.validate_contract(result,self.after_map,self.helpers)
        for n,v in self.after.items():self.assertEqual((self.source/n).read_bytes(),v)
    def test_late_dependency_drift_never_partially_patches_product(self):
        name=next(n for n in reversed(policy.SOURCE_FILES) if n not in policy.REPLACEMENTS);(self.source/name).write_bytes(self.before[name]+b'// drift')
        with self.assertRaises(ValueError):policy.apply(self.source)
        for n in policy.REPLACEMENTS:self.assertEqual((self.source/n).read_bytes(),self.before[n])
    def test_missing_dependency_never_partially_patches_product(self):
        name=next(n for n in reversed(policy.SOURCE_FILES) if n not in policy.REPLACEMENTS);(self.source/name).unlink()
        with self.assertRaises(ValueError):policy.apply(self.source)
        for n in policy.REPLACEMENTS:self.assertEqual((self.source/n).read_bytes(),self.before[n])
    def test_duplicate_verified_product_anchor_is_rejected(self):
        name=next(iter(policy.REPLACEMENTS));old,new=policy.REPLACEMENTS[name][0];raw=self.before[name]+old.encode();(self.source/name).write_bytes(raw)
        changed=dict(self.before_map);changed[name]=hashlib.sha256(raw).hexdigest()
        with patch.object(policy,'INPUT_SOURCE_SHA256',changed),self.assertRaises(ValueError):policy.apply(self.source)
        self.assertEqual((self.source/name).read_bytes(),raw)
    def test_reapplication_cannot_refresh_the_before_pin(self):
        policy.apply(self.source)
        with self.assertRaises(ValueError):policy.apply(self.source)
        for n,v in self.after.items():self.assertEqual((self.source/n).read_bytes(),v)
    def test_symlink_dependency_does_not_change_any_source(self):
        name=next(n for n in reversed(policy.SOURCE_FILES) if n not in policy.REPLACEMENTS);p=self.source/name;p.unlink();target=self.source/'held.rs';target.write_bytes(self.before[name]);p.symlink_to(target)
        with self.assertRaises(ValueError):policy.apply(self.source)
        self.assertEqual(target.read_bytes(),self.before[name])
        for n in policy.REPLACEMENTS:self.assertEqual((self.source/n).read_bytes(),self.before[n])
    def test_coherent_old_source_and_proof_are_rejected(self):
        result=policy.apply(self.source);result['afterSha256']=dict(self.before_map)
        with self.assertRaises(ValueError):policy.validate_contract(result,self.before_map,self.helpers)
    def test_proof_schema_current_source_and_helper_fail_closed(self):
        result=policy.apply(self.source);cases=[]
        for key in result:
            bad=copy.deepcopy(result);bad.pop(key);cases.append(bad)
        bad=copy.deepcopy(result);bad['extra']=True;cases.append(bad)
        for key in ['beforeSha256','afterSha256']:
            for name in policy.SOURCE_FILES:
                bad=copy.deepcopy(result);bad[key][name]='0'*64;cases.append(bad)
        bad=copy.deepcopy(result);bad['helperSha256']='0'*64;cases.append(bad)
        for bad in cases:
            with self.subTest(proof=bad),self.assertRaises(ValueError):policy.validate_contract(bad,self.after_map,self.helpers)
        for sources,helpers in [({},self.helpers),(self.after_map,{})]:
            with self.assertRaises(ValueError):policy.validate_contract(result,sources,helpers)
    def test_existing_writer_predicate_is_a_required_dependency(self):
        name='third_party/rhwp/src/serializer/hwpx/section.rs';raw=self.before[name].replace(b'!imported_stored_origin',b'imported_stored_origin');(self.source/name).write_bytes(raw)
        before=dict(self.before_map);after=dict(self.after_map);before[name]=after[name]=hashlib.sha256(raw).hexdigest()
        with patch.object(policy,'INPUT_SOURCE_SHA256',before),patch.object(policy,'OUTPUT_SOURCE_SHA256',after),self.assertRaises(ValueError):policy.apply(self.source)
        for n in policy.REPLACEMENTS:self.assertEqual((self.source/n).read_bytes(),self.before[n])
RAW_SOURCE=ROOT/'.work/hop'
RUSTC=ROOT/'.work/tooling/rustup/toolchains/1.93.1-x86_64-unknown-linux-gnu/bin/rustc'
RHWP_SOURCE_COMMIT='c5208776a4d6c53eb228ad240a5253f79934eb19'

def fixed_raw_sources():
    # Preparation tests must survive normal product preparation of .work/hop.
    # Read only the already-present immutable public Git objects, and bind every
    # blob to its reviewed raw digest before a helper can consume the fixture.
    expected={**policy.INPUT_SOURCE_SHA256,**stored_lineseg_origin.INPUT_SOURCE_SHA256}
    result={}
    for name,digest in expected.items():
        relative=name.removeprefix('third_party/rhwp/')
        if relative==name:raise AssertionError('Unreviewed fixture source root')
        read=subprocess.run(['git','--no-replace-objects','--no-pager','-C',str(RAW_SOURCE/'third_party/rhwp'),
            'show','--no-textconv',RHWP_SOURCE_COMMIT+':'+relative],
            env={'PATH':'/usr/bin:/bin','GIT_NO_LAZY_FETCH':'1','GIT_TERMINAL_PROMPT':'0',
                 'GIT_CONFIG_GLOBAL':os.devnull,'GIT_CONFIG_NOSYSTEM':'1'},capture_output=True)
        if read.returncode:raise AssertionError('Fixed public source object is not locally available; prepare it through the parent fixed-fetch step: '+name)
        if hashlib.sha256(read.stdout).hexdigest()!=digest:raise AssertionError('Fixed public source bytes differ: '+name)
        result[name]=read.stdout
    return result

@unittest.skipUnless((RAW_SOURCE/'third_party/rhwp/src/serializer/hwpx/roundtrip.rs').is_file(), 'pinned upstream checkout is not staged')
class CurrentSourcePreparationTests(unittest.TestCase):
    def test_preparation_fixture_never_reads_mutable_working_tree_bytes(self):
        read=Path.read_bytes
        def isolated(path):
            if path.is_relative_to(RAW_SOURCE):
                raise AssertionError('The preparation fixture must read fixed Git blobs, not mutable checkout bytes')
            return read(path)
        with patch.object(Path,'read_bytes',isolated):
            self.test_current_reviewed_source_prepares_without_changing_the_checkout()

    def test_current_reviewed_source_prepares_without_changing_the_checkout(self):
        before=fixed_raw_sources()
        with tempfile.TemporaryDirectory() as folder:
            target=Path(folder)
            for name,raw in before.items():
                path=target/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
            stored_lineseg_origin.apply(target)
            staged={name:policy.sha(target/name) for name in policy.SOURCE_FILES}
            receipt=policy.apply(target)
            policy.validate_contract(receipt,receipt['afterSha256'],{policy.HELPER:policy.sha(ROOT/policy.HELPER)})
            self.assertEqual(receipt['beforeSha256'],staged)
            with self.assertRaises(ValueError):policy.apply(target)

class HistoricalSourcePinTests(unittest.TestCase):
    def test_original_input_and_output_dictionary_bytes_are_preserved(self):
        source=(ROOT/policy.HELPER).read_text();tree=ast.parse(source)
        expected={'HISTORICAL_INPUT_SOURCE_SHA256':'91b080fcc727904468c92a4e5957bc71b82a14eebf42efe32f69aab9abbc32d9',
                  'HISTORICAL_OUTPUT_SOURCE_SHA256':'058f75e6f86eafe7cccbc1ea26408d948cd8b72e52750cba5d7ad535e9eecc74'}
        found={node.targets[0].id:hashlib.sha256(ast.get_source_segment(source,node.value).encode()).hexdigest()
               for node in tree.body if isinstance(node,ast.Assign) and isinstance(node.targets[0],ast.Name) and node.targets[0].id in expected}
        self.assertEqual(found,expected)


# These owned model inputs compile the real generated oracle, not a Python
# translation of it. The traversal below is read from the pinned public source.
# Full rhwp integration is a separate build gate; only inert model plumbing is
# supplied here so domain and cache decisions remain cheap and deterministic.
RUST_MODELS=r'''
use std::collections::BTreeSet;
#[derive(Debug)] pub enum TestError { RenderError(String) }
mod error { pub use crate::TestError as HwpError; }
mod document_core {
    #[derive(Clone,Copy,Debug,PartialEq,Eq,PartialOrd,Ord)]
    pub enum BinDataRetentionKey { Storage(u16), ExternalLink(usize) }
}
pub struct DocumentCore { pub doc:model::document::Document, pub loaded_unreferenced_bin_data:BTreeSet<document_core::BinDataRetentionKey> }
impl DocumentCore { pub fn document(&self)->&model::document::Document { &self.doc } }
mod model {
    pub mod bin_data {
        pub const MAX_BIN_DATA_BYTES:usize=256*1024*1024;
        #[derive(Clone)] pub enum BinDataBytes { Loaded(Vec<u8>) }
        pub struct Deflated { pub crc32:u32,pub uncompressed_size:u64,pub compressed_bytes:Vec<u8> }
        impl BinDataBytes {
            pub fn load_deflated_zip_entry(&self)->Option<Deflated>{None}
            pub fn load_limited_shared(&self,max:usize)->Option<std::sync::Arc<[u8]>>{match self{Self::Loaded(v) if v.len()<=max=>Some(v.clone().into()),_=>None}}
        }
        #[derive(Clone)] pub struct BinDataContent {pub id:u16,pub extension:String,pub data:BinDataBytes}
        #[derive(Clone,Copy,PartialEq)] pub enum BinDataType {Link,Embedding}
        #[derive(Clone)] pub struct BinData {pub storage_id:u16,pub data_type:BinDataType,pub abs_path:Option<String>,pub rel_path:Option<String>}
    }
    pub mod shape {
        use super::paragraph::Paragraph;
        #[derive(Clone,Default)] pub struct Image {pub bin_data_id:u16}
        #[derive(Clone,Default)] pub struct Fill {pub image:Option<Image>}
        #[derive(Clone,Default)] pub struct Caption {pub paragraphs:Vec<Paragraph>}
        #[derive(Clone,Default)] pub struct DrawingObjAttr {pub fill:Fill,pub caption:Option<Caption>,pub text_box:Option<Caption>}
        #[derive(Clone,Default)] pub struct Picture {pub image_attr:Image,pub caption:Option<Caption>}
        #[derive(Clone,Default)] pub struct OleShape {pub drawing:DrawingObjAttr,pub caption:Option<Caption>,pub chart_id_ref:Option<String>,pub bin_data_id:u32,pub chart_switch_fallback:Option<Box<OleShape>>}
        #[derive(Clone,Default)] pub struct Group {pub children:Vec<ShapeObject>,pub caption:Option<Caption>}
        #[derive(Clone,Default)] pub struct Chart {pub drawing:DrawingObjAttr,pub caption:Option<Caption>}
        #[derive(Clone)] pub enum ShapeObject {Picture(Picture),Ole(Box<OleShape>),Group(Group),Chart(Chart),Other(DrawingObjAttr)}
        impl ShapeObject {pub fn drawing_mut(&mut self)->Option<&mut DrawingObjAttr>{match self{Self::Ole(o)=>Some(&mut o.drawing),Self::Chart(c)=>Some(&mut c.drawing),Self::Other(d)=>Some(d),_=>None}}}
    }
    pub mod control {
        use super::{paragraph::Paragraph,shape::{Caption,Picture,ShapeObject},document::SectionDef};
        #[derive(Clone,Default)] pub struct Table {pub cells:Vec<Caption>,pub caption:Option<Caption>}
        #[derive(Clone,Default)] pub struct Field {pub memo_paragraphs:Vec<Paragraph>}
        #[derive(Clone)] pub enum Control {Picture(Picture),Shape(Box<ShapeObject>),Table(Table),Header(Caption),Footer(Caption),Footnote(Caption),Endnote(Caption),HiddenComment(Caption),Field(Field),SectionDef(SectionDef),Other}
    }
    pub mod paragraph {
        use super::control::Control;
        #[derive(Clone,Default,Debug,PartialEq)] pub struct LineSeg {pub tag:u32,pub line_height:i32,pub text_height:i32,pub vertical_pos:i32}
        impl LineSeg {pub const TAG_EMPTY_SEGMENT:u32=1;pub const TAG_IMPLEMENTATION_PROPERTY:u32=1<<31;}
        #[derive(Clone,Default)] pub struct Paragraph {pub text:String,pub controls:Vec<Control>,pub line_segs:Vec<LineSeg>,pub layout_only_fill_lines:usize,pub source_line_seg_vertical_pos:Option<Vec<i32>>,pub rebuilt_source_line_frame:bool,pub layout_space_metrics:Vec<i32>,pub tab_extended:Vec<[u16;7]>,pub dirty:bool,pub rebased:bool}
        impl Paragraph {
            pub fn serializable_line_segs(&self)->&[LineSeg]{&self.line_segs[..self.line_segs.len().saturating_sub(self.layout_only_fill_lines)]}
            pub fn stored_text_partition_is_dirty(&self)->bool{self.dirty}
            pub fn rebased_single_table_row(&self)->bool{self.rebased}
        }
        __TAB_PREDICATE__
    }
    pub mod document {
        use super::{paragraph::Paragraph,shape::Fill,bin_data::{BinData,BinDataContent}};
        #[derive(Clone,Default)] pub struct Font {pub is_embedded:bool,pub resolved_bin_data_id:Option<u16>,pub subst_font:Option<Box<Font>>}
        #[derive(Clone,Default)] pub struct Bullet {pub raw_para_head:Option<()>,pub image_data:Vec<u8>,pub image_bullet:i32,pub reference:Option<u16>}
        impl Bullet {pub fn image_reference(&self)->Option<u16>{self.reference}}
        #[derive(Clone,Default)] pub struct Border {pub fill:Fill}
        #[derive(Clone,Default)] pub struct Master {pub paragraphs:Vec<Paragraph>}
        #[derive(Clone,Default)] pub struct SectionDef {pub master_pages:Vec<Master>}
        #[derive(Clone,Default)] pub struct Section {pub paragraphs:Vec<Paragraph>,pub section_def:SectionDef}
        #[derive(Clone,Default)] pub struct DocInfo {pub bin_data_list:Vec<BinData>,pub font_faces:Vec<Vec<Font>>,pub border_fills:Vec<Border>,pub bullets:Vec<Bullet>}
        #[derive(Clone,Default)] pub struct Document {pub sections:Vec<Section>,pub doc_info:DocInfo,pub bin_data_content:Vec<BinDataContent>}
    }
    pub mod identity {pub mod walk { __IDENTITY_WALK__ }}
}
mod serializer {pub mod line_cache { __LINE_POLICY__ } pub mod hwpx { pub mod roundtrip { use crate::model::document::Document; __GENERATED__ }}}
'''

RUST_CASES=r'''
use serializer::hwpx::roundtrip::{hwpx_persistence_expected_document,hwpx_persistence_resources_match,hwpx_persistence_document};
use model::{bin_data::*,document::*,paragraph::*,shape::*,control::*};
use document_core::BinDataRetentionKey::{Storage,ExternalLink};
fn item(id:u16,extension:&str,bytes:&[u8])->BinDataContent{BinDataContent{id,extension:extension.into(),data:BinDataBytes::Loaded(bytes.to_vec())}}
fn record(id:u16,uri:Option<&str>)->BinData{BinData{storage_id:id,data_type:if uri.is_some(){BinDataType::Link}else{BinDataType::Embedding},abs_path:uri.map(str::to_owned),rel_path:None}}
fn core(items:Vec<BinDataContent>,records:Vec<BinData>,refs:&[u16],keep:&[document_core::BinDataRetentionKey])->DocumentCore{
    let mut p=Paragraph::default();p.controls=refs.iter().map(|&id|Control::Picture(Picture{image_attr:Image{bin_data_id:id},..Default::default()})).collect();
    DocumentCore{doc:Document{bin_data_content:items,doc_info:DocInfo{bin_data_list:records,..Default::default()},sections:vec![Section{paragraphs:vec![p],..Default::default()}]},loaded_unreferenced_bin_data:keep.iter().copied().collect()}
}
fn row(v:i32)->LineSeg{LineSeg{vertical_pos:v,line_height:20,text_height:15,..Default::default()}}
fn paragraph(v:i32)->Paragraph{Paragraph{text:"owned".into(),line_segs:vec![row(v)],..Default::default()}}
#[test] fn original_storage_font_and_chart_bytes_are_retained(){
    let mut c=core(vec![item(1,"png",b"live"),item(2,"png",b"original orphan"),item(3,"ttf",b"font bytes"),item(60001,"ooxml_chart",b"chart xml")],vec![record(1,None),record(2,None),record(3,None)],&[1],&[Storage(2)]);
    c.doc.doc_info.font_faces=vec![vec![Font{is_embedded:true,resolved_bin_data_id:Some(3),..Default::default()}]];
    let out=hwpx_persistence_expected_document(&c).unwrap();assert_eq!(out.bin_data_content.len(),4);
    let mut bad=out.clone();bad.bin_data_content.iter_mut().find(|x|x.id==2).unwrap().data=BinDataBytes::Loaded(b"wrong orphan".to_vec());
    assert!(!hwpx_persistence_resources_match(&out,&bad));
    let mut bad=out.clone();bad.bin_data_content.retain(|x|x.id!=60001);assert!(!hwpx_persistence_resources_match(&out,&bad));
}
#[test] fn external_link_retention_does_not_merge_zero_ids(){
    let c=core(vec![item(0,"",b""),item(0,"",b"")],vec![record(0,Some("first")),record(0,Some("second"))],&[],&[ExternalLink(1)]);
    let out=hwpx_persistence_expected_document(&c).unwrap();assert_eq!(out.doc_info.bin_data_list.len(),1);assert_eq!(out.doc_info.bin_data_list[0].abs_path.as_deref(),Some("second"));
    let mut bad=out.clone();bad.doc_info.bin_data_list[0].abs_path=Some("first".into());assert!(!hwpx_persistence_resources_match(&out,&bad));
}
#[test] fn live_hwp3_external_link_keeps_its_nonzero_record_identity(){
    let c=core(vec![item(0,"",b"")],vec![record(7,Some("hwp3-uri"))],&[1],&[]);
    let out=hwpx_persistence_expected_document(&c).unwrap();assert_eq!(out.doc_info.bin_data_list.len(),1);assert_eq!(out.doc_info.bin_data_list[0].abs_path.as_deref(),Some("hwp3-uri"));
}
#[test] fn picture_added_after_chart_uses_content_position(){
    let c=core(vec![item(5,"png",b"original"),item(60001,"ooxml_chart",b"chart"),item(8,"png",b"new image")],vec![record(5,None),record(8,None)],&[3],&[Storage(5)]);
    let out=hwpx_persistence_expected_document(&c).unwrap();assert_eq!(out.bin_data_content.len(),3);
    let Control::Picture(p)=&out.sections[0].paragraphs[0].controls[0]else{panic!()};assert_eq!(p.image_attr.bin_data_id,2);
    let mut bad=out.clone();bad.bin_data_content.iter_mut().find(|x|x.id==2).unwrap().data=BinDataBytes::Loaded(b"other image".to_vec());assert!(!hwpx_persistence_resources_match(&out,&bad));
}
#[test] fn two_pictures_after_chart_keep_distinct_source_bindings(){
    let c=core(vec![item(1,"png",b"kept original"),item(60001,"ooxml_chart",b"kept chart"),item(60002,"png",b"picture A"),item(60003,"png",b"picture B")],vec![record(1,None),record(60002,None),record(60003,None)],&[3,4],&[Storage(1)]);
    let out=hwpx_persistence_expected_document(&c).unwrap();
    let refs:Vec<_>=out.sections[0].paragraphs[0].controls.iter().map(|control|match control{Control::Picture(p)=>p.image_attr.bin_data_id,_=>panic!()}).collect();
    assert_eq!(refs,vec![2,3]);
    // Independent final HWPX namespace: both pictures and preserved owners stay
    // distinct. No exporter/importer chooses these authored expected bindings.
    let expected=core(vec![item(1,"png",b"kept original"),item(2,"png",b"picture A"),item(3,"png",b"picture B"),item(60001,"ooxml_chart",b"kept chart")],vec![record(1,None),record(2,None),record(3,None)],&[2,3],&[]).doc;
    assert!(hwpx_persistence_resources_match(&expected,&out));
    let mut aliased=out.clone();let Control::Picture(p)=&mut aliased.sections[0].paragraphs[0].controls[1]else{panic!()};p.image_attr.bin_data_id=2;assert!(!hwpx_persistence_resources_match(&expected,&aliased));
    let mut wrong_bytes=out.clone();wrong_bytes.bin_data_content.iter_mut().find(|x|x.id==3).unwrap().data=BinDataBytes::Loaded(b"picture A".to_vec());assert!(!hwpx_persistence_resources_match(&expected,&wrong_bytes));
    let mut dropped=out.clone();dropped.bin_data_content.retain(|x|x.id!=3);assert!(!hwpx_persistence_resources_match(&expected,&dropped));
}
#[test] fn ambiguous_descriptor_and_wrong_retention_role_fail_closed(){
    let bad=core(vec![item(1,"png",b"bytes")],vec![record(0,None)],&[1],&[]);assert!(hwpx_persistence_expected_document(&bad).is_none());
    let bad=core(vec![item(1,"png",b"bytes")],vec![record(1,None)],&[],&[ExternalLink(0)]);assert!(hwpx_persistence_expected_document(&bad).is_none());
}
#[test] fn original_storage_does_not_become_an_external_link_key(){
    let c=core(vec![item(0,"",b""),item(4,"png",b"orphan")],vec![record(0,Some("drop")),record(4,None)],&[],&[Storage(4)]);
    let out=hwpx_persistence_expected_document(&c).unwrap();assert_eq!(out.bin_data_content.len(),1);assert!(out.doc_info.bin_data_list.iter().all(|x|x.data_type!=BinDataType::Link));
}
#[test] fn body_source_frame_requirement_does_not_spread_into_sublists(){
    let mut source=paragraph(1);source.source_line_seg_vertical_pos=Some(vec![10]);
    let mut other=paragraph(2);other.controls.push(Control::Header(Caption{paragraphs:vec![paragraph(30)]}));
    let live=Document{sections:vec![Section{paragraphs:vec![source,other],section_def:SectionDef{master_pages:vec![Master{paragraphs:vec![paragraph(40)]}]}}],..Default::default()};
    let out=hwpx_persistence_document(&live);assert!(out.sections[0].paragraphs[1].line_segs.is_empty());
    let Control::Header(h)=&out.sections[0].paragraphs[1].controls[0]else{panic!()};assert_eq!(h.paragraphs[0].line_segs,vec![row(30)]);
    assert_eq!(out.sections[0].section_def.master_pages[0].paragraphs[0].line_segs,vec![row(40)]);assert_eq!(live.sections[0].paragraphs[1].line_segs,vec![row(2)]);
}
#[test] fn malformed_short_or_runtime_suffix_snapshot_is_not_stored_source(){
    for positions in [vec![10],vec![10,20,30]] {
        let mut p=paragraph(1);p.line_segs.extend([row(2),row(3)]);p.layout_only_fill_lines=1;p.source_line_seg_vertical_pos=Some(positions);
        let before=p.line_segs.clone();
        let live=Document{sections:vec![Section{paragraphs:vec![p],..Default::default()}],..Default::default()};
        let out=hwpx_persistence_document(&live);
        assert!(out.sections[0].paragraphs[0].line_segs.is_empty());
        assert_eq!(live.sections[0].paragraphs[0].line_segs,before);
        assert_eq!(live.sections[0].paragraphs[0].layout_only_fill_lines,1);
    }
}
#[test] fn source_snapshot_matches_owned_prefix_before_runtime_suffix_is_removed(){
    let mut p=paragraph(1);p.line_segs.extend([row(2),row(3)]);p.layout_only_fill_lines=1;p.source_line_seg_vertical_pos=Some(vec![10,20]);
    let live=Document{sections:vec![Section{paragraphs:vec![p],..Default::default()}],..Default::default()};let out=hwpx_persistence_document(&live);
    assert_eq!(out.sections[0].paragraphs[0].line_segs,vec![row(10),row(20)]);assert_eq!(live.sections[0].paragraphs[0].line_segs.len(),3);
}
#[test] fn dirty_unresolved_tab_rebased_and_synthetic_partitions_are_not_persisted(){
    let mut dirty=paragraph(1);dirty.dirty=true;
    let mut tab=paragraph(2);tab.text="\t".into();tab.layout_space_metrics=vec![1];
    let mut rebased=paragraph(3);rebased.rebased=true;
    let mut synthetic=paragraph(4);synthetic.line_segs[0].tag=LineSeg::TAG_IMPLEMENTATION_PROPERTY;
    for p in [dirty,tab,rebased,synthetic]{let live=Document{sections:vec![Section{paragraphs:vec![p],..Default::default()}],..Default::default()};assert!(hwpx_persistence_document(&live).sections[0].paragraphs[0].line_segs.is_empty());}
}
#[test] fn normal_source_tabs_and_mixed_rows_are_not_blanket_dropped(){
    let mut p=paragraph(1);p.text="\t".into();p.line_segs.push(LineSeg{tag:LineSeg::TAG_IMPLEMENTATION_PROPERTY,..row(2)});
    let live=Document{sections:vec![Section{paragraphs:vec![p],..Default::default()}],..Default::default()};assert_eq!(hwpx_persistence_document(&live).sections[0].paragraphs[0].line_segs.len(),2);
}
#[test] fn imported_flagged_rows_need_complete_sized_source_ownership(){
    let mut p=paragraph(1);p.line_segs[0].tag=LineSeg::TAG_IMPLEMENTATION_PROPERTY;p.source_line_seg_vertical_pos=Some(vec![40]);
    let live=Document{sections:vec![Section{paragraphs:vec![p.clone()],..Default::default()}],..Default::default()};let out=hwpx_persistence_document(&live);
    let mut expected=row(40);expected.tag=LineSeg::TAG_IMPLEMENTATION_PROPERTY;assert_eq!(out.sections[0].paragraphs[0].line_segs,vec![expected]);
    for kind in 0..4{
        let mut bad=p.clone();match kind{0=>bad.source_line_seg_vertical_pos=Some(vec![]),1=>bad.line_segs[0].tag|=LineSeg::TAG_EMPTY_SEGMENT,2=>bad.line_segs[0].line_height=0,_=>bad.line_segs[0].text_height=0}
        let mut body=Paragraph::default();body.controls.push(Control::Header(Caption{paragraphs:vec![bad]}));
        let live=Document{sections:vec![Section{paragraphs:vec![body],..Default::default()}],..Default::default()};let out=hwpx_persistence_document(&live);
        let Control::Header(h)=&out.sections[0].paragraphs[0].controls[0]else{panic!()};assert!(h.paragraphs[0].line_segs.is_empty());
    }
}
'''

def rust_function(source,name):
    start=source.index('pub fn '+name+'(') if 'pub fn '+name+'(' in source else source.index('fn '+name+'(')
    begin=source.index('{',start);depth=1;end=begin+1
    while depth:
        depth+=(source[end]=='{')-(source[end]=='}');end+=1
    return source[start:end]

@unittest.skipUnless(RUSTC.is_file() and (RAW_SOURCE/'third_party/rhwp/src/model/identity/walk.rs').is_file(), 'reviewed standalone Rust toolchain/source is not staged')
class GeneratedRustOracleTests(unittest.TestCase):
    def test_real_generated_resource_and_line_context_decisions(self):
        core=RAW_SOURCE/'third_party/rhwp'
        walker=(core/'src/model/identity/walk.rs').read_text().split('#[derive(Clone, Copy)]')[0]
        tab=rust_function((core/'src/model/paragraph.rs').read_text(),'tab_ext_is_placeholder')
        # Use the reviewed raw object plus this exact owned-prefix patch, even
        # while the parent is validating another prepared checkout generation.
        name='third_party/rhwp/src/serializer/line_cache.rs';line=fixed_raw_sources()[name]
        for before,after in stored_lineseg_origin.REPLACEMENTS[name]:
            self.assertEqual(line.count(before.encode()),1)
            line=line.replace(before.encode(),after.encode(),1)
        self.assertEqual(hashlib.sha256(line).hexdigest(),stored_lineseg_origin.OUTPUT_SOURCE_SHA256[name])
        line=line.decode()
        line='\n'.join(s for s in line.splitlines() if not s.startswith('//!'))
        models=RUST_MODELS.replace('__IDENTITY_WALK__',walker).replace('__TAB_PREDICATE__',tab).replace('__LINE_POLICY__',line)
        generated=policy.REPLACEMENTS['third_party/rhwp/src/serializer/hwpx/roundtrip.rs'][0][1]
        generated=generated[:generated.rfind('/// IR diff 결과')]
        for forbidden in ('project_exported_line_caches','prune_unreferenced_bin_data','hwpx_export_expected_document('):
            self.assertNotIn(forbidden,generated)
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/'oracle.rs';binary=Path(folder)/'oracle-tests';source.write_text(models.replace('__GENERATED__',generated)+'\n'+RUST_CASES)
            env={'PATH':str(RUSTC.parent)+':/usr/bin:/bin','RUSTUP_HOME':str(ROOT/'.work/tooling/rustup'),'CARGO_HOME':str(ROOT/'.work/tooling/cargo'),'TMPDIR':folder}
            built=subprocess.run([str(RUSTC),'--edition=2021','--test',str(source),'-o',str(binary)],env=env,text=True,capture_output=True)
            self.assertEqual(built.returncode,0,built.stderr)
            run=subprocess.run([str(binary),'--nocapture'],env=env,text=True,capture_output=True)
            self.assertEqual(run.returncode,0,run.stdout+run.stderr)
            self.assertIn('13 passed',run.stdout)

if __name__=='__main__':unittest.main()
