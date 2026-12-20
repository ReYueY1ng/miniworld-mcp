# Live verification (2026-12-20)

## Final criteria checks
- PASS headless_keep_open_rejected
- PASS empty_open_created
- PASS empty_root_guard_blocks
- PASS template_project_created
- PASS template_ui_node_add_ok
- PASS template_tree_has_children
- PASS ui_guard_not_found
- PASS skill_error_has_root_cause
- PASS shot_structured_and_image
- PASS shot_sha_matches
- PASS prefab_created
- PASS root_uuid_present
- PASS short_vector_invalid
- PASS no_transform_side_effect
- PASS child_added
- PASS tree_root_uuid
- PASS tree_child_uuid
- PASS copyid_synced
- PASS wait_nodecount
- PASS prefab_deleted
- PASS prefab_absent_after_delete
- PASS script_created
- PASS cross_delete_refused
- PASS script_survived
- PASS script_deleted
- PASS script_absent
- PASS leaked_ui_resource_cleaned

## Historical pre-protection attempts (kept for audit; superseded by protection below)
- FAIL(at that time) ui_node_add_ok
- FAIL(at that time) ui_tree_has_child
- FAIL(at that time) ui_node_add_explicit_parent_ok
- FAIL(at that time) ui_tree_has_child_explicit

The first headless keep_open + ui_node add attempt reproduced the hang (TIMEOUT/C++ exception) and led to the final protection: headless keep_open is rejected, empty-root add is blocked, and template+open_editor=true succeeds.

## Notes
- All temporary prefabs/scripts/UI resources created in this run were deleted and verified with list_resources uuid found=false.
- list_resources name_prefix audit_ still shows stale duplicate ResourceDataMgr rows (pre-existing deletion/index issue); individual uuid lookup/delete reports not found for them.
- fgui shot PNG 1505x848 sha256 matches structuredContent.result.sha256; image block preserved through ResultRenderingMiddleware.
