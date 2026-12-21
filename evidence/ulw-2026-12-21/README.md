# 2026-12-21 ULW fix & live verification (realtest, owid=10638907632857, uin=273640665)

Environment: miniworld-mcp 3.2.0 working tree on main (start a40867e), MWRC host 127.0.0.1:11460, Mini World 1.61.0 (171233) via umu-run/GE-Proton. Working tree keeps the user's uncommitted `config.json` bypass (`allow_global_exec: true`); the two offline tests that assert the committed config are therefore excluded from the pytest run below.

## Commits in this pass
- 047d2cc fix(resources): keep cfgId-less resources separate and bound merge state
- 86b94ca fix(ai): let ai_blackboard var_type names reach the Lua normalizer
- 96f1b60 fix(validation): classify bad inputs as INVALID_PARAMS and tighten array/log checks
- 53a2bf5 fix(facade): unify catalog limits, confirm/close guards and capability metadata
- 132af8c fix(prefab): restore disk prefab reload and normalize UI node payloads
- 8d3b613 fix(ui): save through the editor model manager while the editor is open
- 263268a style(tests): wrap long lines in new regression tests
- 6d242b7 fix(ai): include validation issues in ai_tree finalize failures

## Offline checks (captured in this directory)
- `ruff check .` -> All checks passed! (`ruff.txt`)
- `pytest tests/ -q -k "not test_exec_lua_global_is_disabled_and_confirmed and not test_committed_config_file_is_valid"` -> 467 passed, 3 skipped, 2 deselected (`pytest-summary.txt`, full log `pytest.txt`)
- `python tools/build_client.py --check` -> Syntax check passed (luac5.1 ok); client.lua is up to date (`build-client-check.txt`)
- The 2 deselected tests fail on the pre-existing uncommitted `config.json` change (allow_global_exec=true), not on code changes.

## Real-device verification (realtest, via MCP tools + fgui/mngameloader session)
1. **list_resources (047d2cc)**: created audit_ulw_p1/p2; `list_resources{name_contains:"audit_ulw"}` -> total=2 raw=6 with separate uuids/aliases; unfiltered `list_resources{limit:3}` -> total=56 raw=60 returned=3, no OOM (previous code returned INTERNAL_ERROR/not enough memory and crashed). Offline regressions: cfgless separate rows, 3-way merge sources no combined entries.
2. **AI blackboard var_type (86b94ca)**: live `ai_blackboard action=create var_type="number"` -> success (variable_uuid 7721673594376252633-9370_10029); `var_type="bogus"` -> INVALID_PARAMS with AIDefine.VarDatacfg message. `ai_tree save` on a valid tree auto-finalized (saved:true, layout_mode headless_exact, static_verified:true); `arrange` fell back to headless_finalize (arrange_fallback:true). Finalize on a root-only tree now reports "AI tree validation failed | validation: a savable tree root must have exactly one executable child" (live realtest, 6d242b7).
3. **Validation/error codes (96f1b60)**: live read_debug_log script_type=bogus -> INVALID_PARAMS; level=999 -> INVALID_PARAMS; create_asset material_kind=bogus -> INVALID_PARAMS; create_component trigger open_editor=false -> INVALID_PARAMS; node_component add NoSuchComp -> INVALID_PARAMS; array_op set_member member_name=nope -> INVALID_PARAMS, valid partName -> applied:true.
4. **Facade/metadata (53a2bf5)**: live list_editor_catalog ui_type limit=2 -> total=14 returned=2 limit=2; scene_data limit=2 -> returned=2 limit=2; list_capabilities resource_tools -> list_resources/list_resources/wait_saved/delete_asset; editor_project_assets UI assetType=UI tool=ui_project; component_assets tool=create_component; notes mentions wait_saved; delete_asset missing confirm -> CONFIRM_REQUIRED; prefab_session close uuid=r_none -> NOT_FOUND; create_ui_project assetType=UI; get_ui_tree leaf child_ids serialized as [] (5 occurrences); ui_set bogus prop -> INVALID_PARAMS.
5. **Prefab reload after fresh client restart (132af8c)**: after restarting the client via mngameloader and re-entering realtest, `list_prefabs` -> total=4 (audit_ulw_p1/p2/probe/probe2); `prefab_session open` -> success; `get_prefab_tree` -> success with root uuid; `prefab_node list` -> root; `prefab_session save` -> saved:true bytes=332. Root cause: fresh ScenePrefabMgr lacks UnSerializeObject/SetLibDir; loader now ensures asset globals and builds runtime prefabs via SceneTreeFileMgr:UnSerializeFileToTable + SceneProjectMgr:UnSerializeObject.
6. **UI lifecycle (8d3b613)**: clean sequence on realtest: create template=dialog_panel open_editor=true keep_open=true (uiid 7721691994016148697-9315) -> get_ui_tree -> ui_node add fin_lbl -> ui_set node (text/x) -> ui_set component (text) -> ui_node move -> ui_project save -> {saved:true, via:"UIEditorModelManager.saveEditorProject"} -> delete_asset kind=ui_node confirm=true -> ui_project close -> ping/world OK -> get_ui_tree success (reopened:true, fin_lbl absent). Latest crash log mtime unchanged at 2026-12-21 17:39:23.741595700 (no new crash). Previous direct model:saveProject() with open editor corrupted native editor state and crashed (libEngine.dll+0x202188 / VCRUNTIME memmove); routing to UIEditorModelManager:saveEditorProject() avoids it.

## Cleanup
- Deleted all test prefabs (list_prefabs=0), UI projects (list_resources audit=0, customui/userdefault empty), AI tree audit_ulw_ai (ai_tree list=0, CustomAI only libcommon.db).
- Game client started for QA was stopped; RUN_TMP scratch removed.
- Known residue: table variable audit_1221_tbl (create_table_var has no delete API); config.json remains the user's uncommitted local modification.
