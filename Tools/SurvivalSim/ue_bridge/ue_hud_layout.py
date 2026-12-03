"""(Runs inside Unreal, editor) Lay out WBP_UplinkHUD: chat log + transmit box (bottom-left), help (top-left),
status (top-right). The widget tree itself is created with the UMG toolset."""
import unreal

BP = "/Game/AlienPlanet/Simulation/WBP_UplinkHUD.WBP_UplinkHUD"
T = BP + ":WidgetTree."


def obj(path):
    o = unreal.find_object(None, path)
    if o is None:
        raise RuntimeError("missing " + path)
    return o


def font(widget, size):
    f = widget.get_editor_property("font")
    f.set_editor_property("size", size)
    widget.set_editor_property("font", f)


unreal.EditorAssetLibrary.load_asset(BP)
# chat panel: bottom-left, 920 x 330
cs = obj(T + "Root.CanvasPanelSlot_0")
cs.set_anchors(unreal.Anchors(minimum=unreal.Vector2D(0, 1), maximum=unreal.Vector2D(0, 1)))
cs.set_alignment(unreal.Vector2D(0, 1))
cs.set_position(unreal.Vector2D(24, -24))
cs.set_size(unreal.Vector2D(920, 330))
border = obj(T + "ChatPanel")
border.set_brush_color(unreal.LinearColor(0.01, 0.02, 0.03, 0.62))
border.set_padding(unreal.Margin(14, 10, 14, 10))

log_slot = obj(T + "ChatBox.VerticalBoxSlot_0")
fill = unreal.SlateChildSize(); fill.set_editor_property("size_rule", unreal.SlateSizeRule.FILL)
log_slot.set_size(fill)
log_slot.set_vertical_alignment(unreal.VerticalAlignment.V_ALIGN_BOTTOM)
log = obj(T + "Log")
log.set_text("Uplink standing by.")
log.set_auto_wrap_text(True)
log.set_color_and_opacity(unreal.SlateColor(unreal.LinearColor(0.9, 0.94, 0.97, 1)))
font(log, 15)

row_slot = obj(T + "ChatBox.VerticalBoxSlot_1")
row_slot.set_padding(unreal.Margin(0, 8, 0, 0))
prompt = obj(T + "Prompt")
prompt.set_text("EARTH >")
prompt.set_color_and_opacity(unreal.SlateColor(unreal.LinearColor(0.56, 0.83, 1.0, 1)))
font(prompt, 15)
obj(T + "InputRow.HorizontalBoxSlot_0").set_vertical_alignment(unreal.VerticalAlignment.V_ALIGN_CENTER)
obj(T + "InputRow.HorizontalBoxSlot_0").set_padding(unreal.Margin(0, 0, 10, 0))
in_slot = obj(T + "InputRow.HorizontalBoxSlot_1")
in_slot.set_size(fill)
inp = obj(T + "Input")
inp.set_hint_text("Press T or Enter to transmit to the survivors…")
for k, v in (("clear_keyboard_focus_on_commit", True), ("select_all_text_when_focused", True), ("revert_text_on_escape", True)):
    try:
        inp.set_editor_property(k, v)
    except Exception as e:
        unreal.log_warning(f"{k}: {e}")

help_slot = obj(T + "Root.CanvasPanelSlot_1")
help_slot.set_anchors(unreal.Anchors(minimum=unreal.Vector2D(0, 0), maximum=unreal.Vector2D(0, 0)))
help_slot.set_position(unreal.Vector2D(24, 20))
help_slot.set_auto_size(True)
hl = obj(T + "Help")
hl.set_text("T / Enter  transmit to survivors      Esc  cancel\n"
            "1  free drone (WASD + mouse, E/Q up/down, Shift fast)     2  director cam\n"
            "3-6  follow Mara / Jonah / Lena / Viktor     7-0  overview / cockpit / lake / cargo\n"
            "H  hide help")
hl.set_color_and_opacity(unreal.SlateColor(unreal.LinearColor(0.85, 0.9, 0.95, 0.85)))
hl.set_shadow_offset(unreal.Vector2D(1, 1))
font(hl, 13)

st_slot = obj(T + "Root.CanvasPanelSlot_2")
st_slot.set_anchors(unreal.Anchors(minimum=unreal.Vector2D(1, 0), maximum=unreal.Vector2D(1, 0)))
st_slot.set_alignment(unreal.Vector2D(1, 0))
st_slot.set_position(unreal.Vector2D(-24, 20))
st_slot.set_auto_size(True)
st = obj(T + "Status")
st.set_text("")
st.set_editor_property("justification", unreal.TextJustify.RIGHT)
st.set_color_and_opacity(unreal.SlateColor(unreal.LinearColor(1.0, 0.82, 0.5, 1)))
st.set_shadow_offset(unreal.Vector2D(1, 1))
font(st, 15)

bp = unreal.EditorAssetLibrary.load_asset(BP)
unreal.BlueprintEditorLibrary.compile_blueprint(bp)
unreal.EditorAssetLibrary.save_loaded_asset(bp)
print("HUD_LAYOUT_OK")
