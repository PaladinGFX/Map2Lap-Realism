# Map2Lap 0.7.6

## Track Editor

- **Smooth Road responds sooner.** Ctrl + mouse wheel updates the displayed strength immediately. After a 200 ms pause, the Editor applies the last value in the sequence. The red and blue preview can update while the draft is still saving, and strength adjustments on the same marked stretch share one Undo step.
- **Tool feedback stays visible while work is in progress.** A spinner shows when a tool is calculating, the draft is saving or the 3D view is updating. New hints replace the previous hint in the lower-right corner, so repeated inputs no longer stack messages over the track.
- **Models keep their latest position and rotation.** Moving an Austrian town sign and immediately turning it could make it briefly snap back when the earlier move reached the screen. The Editor now keeps the newer pose. Placing another Library object also preserves the poses of models already in view.
- **Autosave does less work on large drafts.** The Editor sends only changed draft sections and reuses unchanged entries in long model and placement lists. Each autosave stores the draft and its Undo/Redo history together. Existing drafts and their history carry over automatically.
- **Undo and Redo show placement changes sooner.** When you undo or redo a move, turn or resize, loaded rigid objects update on screen while the draft saves. In six measurements on a copy of Heiligenblut Seilbahn, the preview appeared after 0.14 seconds and the confirmed view was ready after 1.22 seconds, down from 4.20 seconds (medians).
- **Local height edits update less scenery.** When smoothing a road, using the Elevation brush or undoing a height change, the Editor updates placed models and library trees whose ground height actually changed.
- **Opening a track shows its name over a contour map.** The loading view appears while the 3D Editor starts and gives way to the first track preview as soon as it is drawn.
- **Selected objects are easier to see.** Short, rounded gold corner marks follow each object's orientation and stay three pixels wide at any zoom. A subtle tint picks out the selected surfaces, even when a narrow wall runs diagonally across the scene.
- **Edit opens wall textures.** Right-click a selected retaining wall or parapet and choose **Edit**, or press **E**, to open the texture picker. You can apply one texture to several selected wall sections at once.

## House Editor

- **Give each storey its own finish.** Choose from six new facade materials, including lime plaster, larch boards and rubble stone. The upper floor, plinth and basement can each have their own material and colour. On buildings with a recorded storey height, you can add floors or a basement. Timber framing follows the window and door openings.
- **Finish the roof.** Choose clay tiles, wood shingles, standing-seam metal, slate, gravel or thatch. Overhanging pitched roofs have a closed underside. Pick one of three chimneys and click the roof preview to position it.
- **Change the windows and doors.** Seven 3D window styles and seven doors have selectable colours. Alpine shutters can be open, half-open or closed. The window-density slider redistributes windows along each row, and you can click individual windows to remove them or restore all removed windows together. Lit 3D panes use the same warm night lighting as the original windows in Assetto Corsa. Their depth test also accounts for distant panes and walls that fall at the same depth.
- **Edit shops and hotels.** Four shop window styles fit the original ground-floor openings independently of the windows above. Choose from three wall signs and two projecting signs. The editor picks up the existing lettering and lets you change the text and colour of each sign separately.
- **Reuse the parts in the Library.** Window, door, shop window, building sign and chimney models have their own categories. The new facade and roof finishes are also available under Textures. Saved house edits appear in the Multiplayer 3D race view.
