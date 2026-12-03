<div align="center">
  <img src="thumbnails/blendkit_logo.png" alt="Logo" width="100" height="100"/>
  <h3 align="center">Blendkit</h3>

  Quick and easy asset search, download and upload directly from Blender.


  ![GitHub Downloads (all assets, all releases)](https://img.shields.io/github/downloads/blenderkit/blenderkit/total?color=blue)
  ![GitHub Downloads (all assets, latest release)](https://img.shields.io/github/downloads/blenderkit/blenderkit/latest/total?color=blue)
  [![GitHub Release](https://img.shields.io/github/v/release/blenderkit/blenderkit?color=green)](https://github.com/BlenderKit/BlenderKit/releases/latest)
  [![Project license](https://img.shields.io/github/license/blenderkit/blenderkit.svg?color=orange)](LICENSE)
  </br>
  ![GitHub commit activity](https://img.shields.io/github/commit-activity/y/blenderkit/blenderkit?color=blue)
  ![GitHub branch check runs](https://img.shields.io/github/check-runs/blenderkit/blenderkit/main?color=green)


</div>

## About
Blendkit is the official, free, open-source Blender add-on for searching, downloading, uploading, and rating assets from the [Blendkit service](https://www.blendkit.com/).

Browse and download a selection of assets for free without an account. A free account lets you bookmark and rate assets. A [Full plan](https://www.blendkit.com/plans/pricing/) unlocks 150,000+ assets, including 81,687+ models, 40,938+ materials, 4,544+ scenes, 14,950+ HDRIs, and 7,063+ brushes, while supporting their creators. The marketplace also offers 600+ Blender add-ons.

## Get started
1. Download the add-on from the [Blendkit website](https://www.blendkit.com/get-blendkit/).
2. Install the .zip file in Blender's `Preferences > Add-ons > Install`, and enable it.
3. Open the Blendkit panel in the 3D Viewport, type what you need, choose the asset you like and drag and drop it into the scene.
4. Enjoy!

For more information, see the [Blendkit documentation](https://github.com/BlenderKit/blenderkit/wiki).

### Add-on variants

Click an add-on's variant-count badge or thumbnail to open its mini asset bar.
For owners and validators, the add-on retrieves variant metadata from the
authenticated asset-detail API so unpublished variants omitted from search can
still be inspected. Validation status remains shared on the parent asset.

## Download troubleshooting

Download errors show the asset name, the reported reason and the last known
download step and percentage. A cancelled download with no status updates does
not, by itself, identify an internet or disk problem. If Blender cannot reach
the local Blendkit Client, the message says so separately.
Long errors are shortened on screen; full diagnostics remain in Blender's console.

Follow the suggested troubleshooting steps and retry. If the failure continues,
open `Preferences > Add-ons > Blendkit > Client log` immediately after the error.
You can copy the log's text into a bug report instead of attaching the file.
Remove credentials or other private information before sharing logs.

## How to contribute
Do you want to participate in the development of Blendkit? Here's how you can help:

- Share the word about Blendkit with your friends and colleagues, or on social media,
- [Become a Creator](https://www.blendkit.com/become-creator/) and upload your assets to Blendkit into Free or Full Plan database,
- Report a bug or request a feature in our [issue tracker](https://github.com/BlenderKit/blenderkit/issues).
- Contribute code - please check information for developers which are available at [CONTRIBUTING.md](https://github.com/BlenderKit/blenderkit/blob/main/CONTRIBUTING.md).
