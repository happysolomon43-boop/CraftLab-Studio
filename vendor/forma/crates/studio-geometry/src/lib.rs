//! In-memory geometry interface for the production asset system.
use forma_core::{Scene, PolyMesh};
use std::fmt::Write;
use forma_lang::{eval_script, Dialect};
use serde_json::{json, Value};
use std::{ffi::{c_char, CStr, CString}, panic::{catch_unwind, AssertUnwindSafe}};

fn mesh_obj(mesh: &PolyMesh) -> Result<String, String> {
    // Preserve corner normals and UV seams for the studio's native R6 mesh importer.
    let mut obj = String::new();
    for v in &mesh.verts {
        writeln!(obj, "v {:.12} {:.12} {:.12}", v.x, v.y, v.z).map_err(|e| e.to_string())?;
    }
    let normals = mesh.compute_corner_normals();
    let mut ni = 0usize;
    let mut ti = 0usize;
    for (fi, face) in mesh.faces.iter().enumerate() {
        let has_uv = face.uvs.len() == face.verts.len();
        for n in &normals[fi] {
            writeln!(obj, "vn {:.12} {:.12} {:.12}", n.x, n.y, n.z).map_err(|e| e.to_string())?;
        }
        if has_uv {
            for uv in &face.uvs {
                writeln!(obj, "vt {:.9} {:.9}", uv[0], uv[1]).map_err(|e| e.to_string())?;
            }
        }
        obj.push('f');
        for (i, v) in face.verts.iter().enumerate() {
            if has_uv {
                write!(obj, " {}/{}/{}", *v+1, ti+i+1, ni+i+1).map_err(|e| e.to_string())?;
            } else {
                write!(obj, " {}//{}", *v+1, ni+i+1).map_err(|e| e.to_string())?;
            }
        }
        obj.push('\n');
        ni += face.verts.len();
        if has_uv { ti += face.verts.len(); }
    }
    Ok(obj)
}

fn evaluate(input: &str) -> Result<Value, String> {
    let req: Value = serde_json::from_str(input).map_err(|e| e.to_string())?;
    let script = req["script"].as_str().ok_or("script required")?;
    if script.len() > 262144 { return Err("recipe exceeds size limit".into()); }
    let dialect = Dialect::parse_name(req["dialect"].as_str().unwrap_or("pipe"))?;
    let mut scene = Scene::new();
    scene.allow_fs_import = false;
    scene.strict_manifold = true;
    let observation = eval_script(&mut scene, dialect, script)?;
    let mesh = scene.merged_scene_mesh().map_err(|e| e.to_string())?.triangulated();
    if mesh.verts.len() > 200000 || mesh.faces.len() > 200000 { return Err("asset exceeds geometry budget".into()); }
    let obj = mesh_obj(&mesh)?;
    let glb = scene.export_scene_glb_bytes_with_options(forma_core::instancing::GlbSceneOptions { preserve_node_names: true, ..Default::default() }).map_err(|e| e.to_string())?;
    let preview = scene.render_preview_scene_bytes(512).map_err(|e| e.to_string())?;
    Ok(json!({"ok":true,"observation":observation,"obj":obj,"glb":glb,"preview":preview,"meters_per_unit":scene.unit.meters_per_unit()}))
}

/// Caller supplies a valid NUL-terminated UTF-8 string and frees the returned string with studio_geometry_free.
#[no_mangle]
pub unsafe extern "C" fn studio_geometry_eval(input: *const c_char) -> *mut c_char {
    let result = catch_unwind(AssertUnwindSafe(|| {
        if input.is_null() { return Err("null input".into()); }
        let s = unsafe { CStr::from_ptr(input) }.to_str().map_err(|e| e.to_string())?;
        evaluate(s)
    }));
    let value = match result { Ok(Ok(v)) => v, Ok(Err(e)) => json!({"ok":false,"error":e}), Err(_) => json!({"ok":false,"error":"geometry kernel panic"}) };
    CString::new(value.to_string()).expect("JSON contains no literal NUL").into_raw()
}

#[no_mangle]
pub unsafe extern "C" fn studio_geometry_free(ptr: *mut c_char) {
    if !ptr.is_null() { drop(unsafe { CString::from_raw(ptr) }); }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn constructs_valid_native_asset() {
        let result = evaluate(r#"{"script":"body = box(2, 3, 4)","dialect":"pipe"}"#).expect("native box");
        assert_eq!(result["ok"], true);
        assert!(result["obj"].as_str().unwrap().contains("vn "));
        assert!(result["glb"].as_array().unwrap().len() > 20);
        assert!(result["preview"].as_array().unwrap().len() > 8);
    }
    #[test]
    fn invalid_geometry_is_rejected() {
        assert!(evaluate(r#"{"script":"body = nonexistent(1)"}"#).is_err());
    }
}
