# Freestyle Video Player

Select **Settings → Language / Idioma / Язык → English**. The selection is saved and applies immediately.

1. **Choose files…** (or **File → Open video…**) selects one or several recordings; earlier ones are in **File → Recent recordings**. When you select several, playback continues through them in recording order at the selected speed. Space plays/pauses; arrow keys move three seconds. F11 or a double-click on the video opens video-only fullscreen; double-click again or press Esc to return.
2. Use **Start / End** (I / O, or K twice) to save a clip, or **Last 20 s** (R) for the last few seconds; hold the button or right-click it to change the duration. Saved clips appear as cards below the video and as marks on the timeline (teal with a trick, orange without).
3. With **Voice after clip** enabled, wait for the microphone-ready indicator, then say a name, trick and optional description. F8 finishes; Shift+F8 cancels. **Note** opens text and suggested fields. Speech language is detected automatically. Choose the microphone in **Notes → Microphone**; your choice is saved.
4. **Notes → Note settings…** controls required trick/description fields and a default name. Make both fields optional to export without dictation. The same dialog sets the **voice note language** (auto, Russian, English, Spanish). In **Note and time…** for a clip you can change its start/end (or press **Now** to take the video position) and delete the clip with its note; **Undo last action** brings it back.
5. **Auto-skip → Region and analysis…** analyzes the recording. Select **Next kayaker** and start playback to skip empty sections. Default: one check every two seconds. Progress uses HH:MM:SS; skipping resumes once a manual seek reaches its new position. Review detection results; whitewater can cause false detections.
6. Select clip cards with Ctrl/Shift and choose **Export… → Export selected…**. Choose a folder and follow the progress in the status bar. Use **Open folder** when the export completes.
7. Since 0.9, one window handles one or two cameras: each recording opens as a one-camera session, and **Two views** adds the second camera's file or ordered parts to the same session; **File → New two-camera session…** starts with both. Clips saved by earlier versions appear when their file is opened. Recording timestamps provide initial alignment; find a matching moment on both cameras to adjust it manually. Playback and clip boundaries are shared; export creates two separate MP4s with one shared note. In fullscreen, drag the second camera's title and resize its lower corner. Sessions retain alignment, parts and PiP settings. [Detailed instructions](MULTICAM.md).

If a source file moves, use **File → Locate source…** and choose the copy. The player verifies it against the full SHA-256 recorded while the original was available. Saved clips then use the new path for playback and export.

Repeat the guided tour from **Help → Getting started…**. Shortcuts can be customized.

Windows, macOS Apple Silicon/Intel and Linux installers include the video engine and local models. All four targets passed their native GitHub Actions checks. See [downloads and installation](DISTRIBUTION.md); sign in to GitHub, download the artifact ZIP and extract your installer. The local Linux `.deb` and archive also remain in `dist/linux-0.7/`.
