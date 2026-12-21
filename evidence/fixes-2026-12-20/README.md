# Real-device test fixes — verification record (2026-12-20)

Scope: fixes for the full 3.2.0 real-device test report in
`/data/home/mini/mwrc-plugins-project/miniworld-mcp`.

## Result

- `tools/check.sh`: **PASS** (ruff, 437 passed / 3 skipped, `build_client.py --check`,
  contract derivation check, `check_docs.py`) — see `check.log`.
- Targeted regression suite `tests/test_real_device_fixes.py`: **29 passed** — see
  `regression-tests.log`; additional fgui/facade cases live in
  `tests/test_fgui_runtime.py` and `tests/test_facade_fixes.py`.
- Real-device availability: **not available in this sandbox** (no Wine/Proton,
  no game executable, no MWRC host/listener); see `real-device-availability.txt`.
  The UI-editor exit crash and live-game cleanup therefore remain unverified on
  the actual client; the code mitigations are covered by offline LuaJIT tests.

## Covered criteria (all PASS in the offline Lua/Python surface)

| Criterion | Evidence |
| --- | --- |
| Emitter create no longer crashes on boolean module | `test_emitter_module_boolean_does_not_crash` |
| UI close waits for async close and closes the editor view; `ui_project open` added | `test_close_ui_project_waits_for_pending_close_and_closes_view`, `test_open_ui_project_reloads_model_and_reports_missing`, `test_get_ui_tree_reopens_a_stale_empty_model` |
| Resource merge/dedupe prefers real prefab UUID, alias lookup, ghost filtering | `test_list_resources_merges_cfg_uuid_and_drops_ghosts` |
| `accept target=resources` uses prefab UUID, not cfgId | `test_accept_resources_uses_prefab_uuid_not_cfg_id` |
| Deletion cleans libs, disk, UI/AI dirs and all duplicate rows | `test_delete_resource_prefab_allows_cleanup_and_removes_ghosts`, `test_delete_resource_cleans_ui_and_ai_disk_projects`, `test_delete_prefab_deletes_disk_only_resource_after_restart` |
| `array_op` bounds/remove/customDef/action code | four `test_array_*` cases |
| Blueprint names preserved after placement; dims and placeholder flags | `test_blueprint_placement_keeps_names_and_real_dims`, `test_blueprint_desc_db_recovers_generated_live_name` |
| AI blackboard var_type aliases, direct fallback, Tool3 metadata | `test_ai_blackboard_*`, `test_ai_blackboard_invalid_var_type_is_invalid_params` |
| AI arrange fallback and finalize default save | `test_official_business_errors_are_not_upstream`, `test_ai_tree_finalize_persists_by_default_in_the_facade` |
| Official business errors mapped to non-transport codes | `test_official_business_errors_are_not_upstream` |
| Enum name/range validation | `test_set_property_enum_accepts_names_and_rejects_out_of_range`, `test_set_property_enum_reads_schema_exporter_catalog` |
| UI parent, preset wait/prefab, init owid/partial, skill catalog root cause | `test_ui_node_add_unknown_parent_is_not_found_before_official_runs`, `test_preset_wait_prefers_wait_prefab_saved`, `test_init_requires_owid_and_rejects_partial_success`, `test_mcp_status_exposes_compact_skill_root_cause` |
| Facade union schema selector annotations and var_type | `test_union_schema_marks_selector_specific_parameters` |
| fgui probe text/STALE_REF/wait/diff/screen/shot | `test_fgui_probe_and_wait_return_stale_ref_and_clear_gone`, `test_fgui_snapshot_diff_marks_scope_changes_instead_of_fake_deltas`, `test_fgui_screen_lists_managed_screens_and_checks_existence`, `test_fgui_shot_inline_false_exposes_stdio_root_and_host_note` |
| Restart prefab reload | `test_restart_reloads_prefabs_from_scene_tree_file_mgr` |
| Empty prefab saves and registers resource | `test_create_prefab_empty_saves_and_registers_a_resource` |
| Empty Lua arrays serialized as `[]` | `test_empty_lua_arrays_are_marked_and_normalized` |
| Missing component code is NOT_FOUND | `test_get_component_code_missing_is_not_found` |
| `config.json` keeps `allow_global_exec=false` | repository config (unchanged) |

## Notes

- The previous `test_bridged_tools.py` assertion that `SKILL_VALIDATION_FAILED`
  surfaces as `UPSTREAM_ERROR` was updated to the new mapped
  `VALIDATION_FAILED` business code while retaining the verbatim upstream
  message/code.
- `open_ui_project` was added as a native handler, bringing the registry to
  63 native + 68 bridged = 131 handlers behind the same 41 advertised tools;
  documentation counts were updated accordingly.
