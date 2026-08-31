# Third-party notices

Agent Observer bundles the following components in its installed form. Each
remains under its own licence.

| Component | Version | Licence | Project |
|---|---|---|---|
| Qt for Python (PySide6-Essentials) | 6.11.2 | LGPL v3 | https://www.qt.io/qt-for-python |
| Qt (runtime libraries, via PySide6) | 6.11.x | LGPL v3 | https://www.qt.io |
| shiboken6 | 6.11.2 | LGPL v3 | https://www.qt.io/qt-for-python |
| pyqtgraph | 0.14.0 | MIT | https://www.pyqtgraph.org |
| NumPy | 2.5.2 | BSD 3-Clause | https://numpy.org |
| psutil | 7.2.2 | BSD 3-Clause | https://github.com/giampaolo/psutil |
| CPython runtime | 3.13.x | PSF Licence 2.0 | https://www.python.org |
| PyInstaller bootloader | 6.22.2 | GPL v2 with a linking exception | https://pyinstaller.org |

## Notes on the licences that carry obligations

**Qt / PySide6 — LGPL v3.** Qt is used as an unmodified shared library and is
dynamically linked; the application's own source is not derived from it. If you
redistribute a build, LGPL v3 requires that recipients can replace the Qt
libraries with their own compatible version — which the `onedir` layout used
here satisfies, because the Qt DLLs sit beside the executable as ordinary
replaceable files rather than being welded into it. Qt's own licence text ships
inside the PySide6 package.

**PyInstaller bootloader — GPL v2 with a linking exception.** The exception
explicitly permits bundling your own application, under any licence, with the
bootloader. Only modifications to the bootloader itself would be covered by the
GPL, and none are made here.

**Everything else** (pyqtgraph, NumPy, psutil, CPython) is under permissive
BSD/MIT/PSF terms and needs only attribution, which this file provides.

## The application's own code

Agent Observer's own source is **MIT licensed** — see [LICENSE](LICENSE). MIT
imposes no obligations on the components above and is compatible with all of
them: it is permissive, so bundling LGPL Qt as a replaceable shared library and
the exception-covered PyInstaller bootloader raises no conflict.

## Regenerating this file

Versions above are the ones the build venv resolved. To check them against a
current build:

```powershell
& "$env:LOCALAPPDATA\AgentObserver\buildvenv\Scripts\python.exe" -m pip list
```
