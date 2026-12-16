# First-time setup (about 2 minutes, once per computer)

FL Multiplayer talks to FL Studio through a "virtual MIDI cable", the same way a keyboard
controller does. You set this up once.

## Windows only: make the two MIDI cables

1. Install loopMIDI (free): https://www.tobias-erichsen.de/software/loopmidi.html
2. Open loopMIDI. In the "New port-name" box type **FLM to FL** and click **+**.
3. Type **FLM from FL** and click **+** again.
4. Leave loopMIDI running (it can start with Windows: right-click its tray icon).

Mac users skip this: FL Multiplayer makes the cables itself. On a Mac, open FL Multiplayer
**before** FL Studio.

## Everyone: tell FL Studio to use them

1. Open FL Multiplayer once (it installs its FL scripts by itself), then open FL Studio.
2. In FL Studio click **Options > MIDI settings**.
   Don't see **FLM to FL**? Click **Rescan devices** in that window (or restart FL Studio).
   On Windows, loopMIDI must be open; on a Mac, FL Multiplayer must be open.
3. In the **Input** list, click **FLM to FL**. Then:
   - click **Enable** so it lights up,
   - in **Controller type**, pick **FL Multiplayer (user)**,
   - set **Port** to **10**.
4. In the **Output** list, click **FLM from FL** and set its **Port** to **10** as well.
5. Close the window. FL remembers this from now on.

When it works, FL Multiplayer shows "FL Studio: connected" once you're in a room.

## Sending notes

Notes don't move by themselves (FL doesn't allow that yet). After you change notes:
open the piano roll, click the **wrench (Tools) menu > Scripting > FLM Push notes**.
Your friends get a yellow alert; they open the same pattern and channel's piano roll and run
**FLM Pull notes**.

## FL Studio versions

Everyone can use a different FL Studio version. The room's people list shows
each person's FL version and app build, and the app warns if yours is too old
for something:

| FL scripting API (shown when FL connects) | What changes |
| --- | --- |
| 33 or newer | Everything works. |
| 26 to 32 | Everything works, but keep the Channel rack's group filter on "All" so channels line up. |
| 13 to 25 | Same, and plugin knobs use the older lookup. |
| older than 13 | No highlights; below 8 no plugin knobs, below 7 no tempo sync, below 4 no Play together. |

Everyone should run the same app build. If someone's is different, the app says so.

## If something doesn't work

- "FL Studio: waiting": restart FL Studio with FL Multiplayer already open, and check step 3.
- "MIDI link: missing loopMIDI ports": loopMIDI isn't running, or a port name is misspelled.
- "Couldn't find FL Studio's settings folder": click **Find FL Studio...** and pick
  Documents > Image-Line > FL Studio > Settings.
- Windows or Mac warns the app is from an unknown developer: on Windows click
  **More info > Run anyway**; on Mac right-click the app, choose **Open**, then **Open** again.
