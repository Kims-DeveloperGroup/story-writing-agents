# Story v3 Interactive CLI design system

The [Workflow demonstration](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=136-2666)
defines the active Story v3 design. The [iTerm2 reference](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=134-135)
maps its screens to terminal cells and links each screen to the corresponding
Workflow frame. The [CLI reference](../reference/cli.md) lists shipped actions.
[Issue #1250](https://github.com/Kims-DeveloperGroup/story-writing-agents/issues/1250)
tracks the move from typed commands to visible controls across the application.

## Themes

**Light** uses Cool Blue surfaces, navy text and a blue action color.
**Dark** uses charcoal surfaces and cyan actions. Both themes distinguish saved
state, warning and destructive decisions through a label and a color role. The
[theme examples](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=129-2665)
show the reference palettes. The CLI uses supported terminal colors for those roles.

Appearance belongs to Story's local preferences. The application uses host colors
when `NO_COLOR` is set. A focus marker, selected or checked state, and action labels
carry meaning when decoration or mouse reporting is unavailable.

## Terminal controls

| Control | Interaction |
| --- | --- |
| Action | Focus or click its visible target. Activate with Enter. |
| Selector | Move focus with the arrow keys or click a visible option. Show the active value separately from focus. |
| Toggle or checkbox | Show `[x]` or `[ ]` beside the label. Use the focused control or click its visible target. |
| Decision | Identify the exact affected command, path or saved revision. Show a cancel path and keep a one-time warning decision separate from the original action. |
| Disabled action | Explain what is unavailable, such as Review before the first Save. Keep keyboard and pointer activation inactive. |

Use terminal cell geometry for all click targets. Recompute the mapping after a
resize, preserve a clear Escape path, and keep controls readable in narrow windows.
The [host-color frame](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=199-209)
shows the Appearance selector with host colors.

## Cutover

The [command map](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=107-2723)
identifies each v3 action's screen. The editor and Commit boards preserve manual Save,
saved-revision review, selected-file diff, confirmation and one-time Ignore as distinct
steps. The [browser demonstration](https://www.figma.com/design/js6oJ5Eskarh2Gy8h6xxRE?node-id=136-2666)
shows the sequence using sample data.

The [archived design record](interactive-cli-design-system.md) and the Figma
Archive pages remain available for earlier delivery evidence. Use the v3 design
system and the current CLI reference for changes.
