# GH Faces

Finds the people in your photos and keeps an album for each person, on your own Windows computer.

- **Your photos stay where they are.** GH Faces never moves, copies, renames or changes a photo. The albums live inside the app.
- **Private.** Face finding runs on your computer. Photos, faces and names are never uploaded. The only internet use is checking GitHub for a newer version (Help menu, can be switched off).
- **Name once.** Faces that look alike are grouped. Name a group and new photos of that person are added to their album by themselves.

## Install

1. Open the [latest release](https://github.com/msaligumba-hub/ghfaces/releases/latest) and download `GHFaces-Setup-x.y.z.exe`.
2. Run it. If Windows says "Windows protected your PC", click **More info → Run anyway** (the installer isn't signed).
3. Open **GH Faces** from the Start menu.

## Use

1. Click **Choose a photo folder** (subfolders are included), or **Scan a whole drive** to look through all of a drive such as D:, a USB drive, or the Google Drive that Google Drive for Desktop adds to This PC. Windows, program and app folders are skipped. The first scan takes a while for a big library; you can keep using the app, and **Stop** carries on later from where it stopped.
2. Open **Unnamed faces**. Each group is someone who appears in several photos. Type their name and press **Name all**.
   If a group mixes people, select the faces that don't belong (Ctrl+click) and name or hide just those.
3. Open **People** and double-click a person to see every photo they're in. Pick **Show photos with: Ana and Ben** to find photos of two people together.
4. Fix mistakes from a person's **Faces** tab (**Not Ana**, **Move to another person**), and answer **Is this Ana?** for faces GH Faces isn't sure about.
5. Add new photos to your folders any time. GH Faces scans for them when it opens and every hour while it's open (File > Scan for new photos automatically), or press **Scan for new photos** (F5). Faces of people you named go into their albums by themselves, and a green bar shows which albums got new photos. Faces it isn't sure about wait under **Is this …?** on that person's page.
6. **Check for updates** at the top right looks for a new version on this GitHub page. GH Faces also checks when it opens and every few hours; when one is out, the button turns green and reads **Update to …**. One click downloads it, installs it and reopens GH Faces with your names and albums kept.

Right-click a photo for **Show in folder** and **Copy file location**.

## Where things are kept

`%LOCALAPPDATA%\GH Faces` holds the library (`library.db`), thumbnails and settings. Uninstalling the app leaves this folder, so reinstalling keeps your names. Delete the folder to start over.

## How it works

- Faces are found with **YuNet** and described with **SFace** (128 numbers per face), both from the [OpenCV model zoo](https://github.com/opencv/opencv_zoo) (MIT and Apache 2.0 licences). They run on the processor; no graphics card is needed.
- A new face joins a named person when it is close to the faces you confirmed for them; less certain ones are asked about under **Is this …?**. Unnamed faces are grouped with the "Chinese whispers" method.
- Tuning values are in `ghfaces/config.py`.

## For developers

```
pip install -r requirements.txt pytest
python tools/get_models.py
python app.py
python -m pytest tests
```

Every push to `main` runs the tests on Windows and builds the installer. Raising the version in `version.json` publishes a new release, which installed copies offer as an update.
