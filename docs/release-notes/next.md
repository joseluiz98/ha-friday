<!-- DRAFT opened 27/12/2026. The version is not decided: the release owner chooses it from all merged changes
     (docs/releasing.md), renames this file to vX.Y.Z.md and replaces each X.Y.Z.
     This draft covers #N (System OTA stage 2).
     Delete this comment and the "(draft)" mark at publish. -->
# F.R.I.D.A.Y. X.Y.Z: the System OTA also updates the Python libraries and the server (draft)

## Behaviour changes

None.

## New features

None.

## Fixes

- **A satellite could stop at a set of system updates that the server had already deleted.** When the newest set stopped counting for one satellite (it failed there, you stopped it, or the satellite went back from it), the server chose the set before it, but the files of that set were gone. The satellite got no update and no message until a new package came out. The server now keeps the files of that set too. If the files of the newest set are lost, for example after a backup is restored, the server closes its changes again in a new set, which needs a new proof. It does not do this for a set that you stopped or went back from. `Promote` refuses a set with no files. (#N)
- **The satellites' voice library could send data to Microsoft.** onnxruntime 1.30.0, on the satellites since v0.2.0, could send a device id and usage events. The update turns this off and removes the files that it left. The server has it off too. (#N)

## Changes by area

- **Server agent:** the System OTA keeps the files of each set that a satellite can still get. (#N)

## House side

None.

## All changes

- feat: System OTA stage 2 (#N)
