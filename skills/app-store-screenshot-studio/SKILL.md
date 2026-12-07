---
name: app-store-screenshot-studio
description: Design and render five-frame portrait App Store screenshot galleries from current app captures and two-line headlines. Use for main listings, custom product pages, and visual audits.
---

# App Store Screenshot Studio

Start with the shopper's goal. Choose five screens from the current build that show how the app helps someone reach it. Write one headline per screen that a shopper can understand at gallery size. Let the visible UI support the claim.

1. Confirm the listing or custom product page, locale, target display, output dimensions and frame order. Check the dimensions for that display in App Store Connect. Record the app version and build alongside the source captures.
2. Capture each screen from the target app on the target device type. Use a demo account with fictional data. Keep the UI, proportions and screen content intact.
3. Copy the example spec into a working directory. Supply the five capture paths, a local TrueType or OpenType font you can use, the canvas dimensions, brand colors and two short headline lines for each frame. Relative paths resolve from the spec's directory.
4. Render with the command in SETUP.md. The renderer fixes the headline size at 140 px on a 2778 px canvas and scales it proportionally. Every phone has the same height and bottom edge, with a 40 px scaled gap below the headline. Rewrite copy that exceeds the width.
5. Inspect review-strip.png at storefront size. Check readability, clipping, headline contrast, device alignment and whether the visible feature supports each claim. Open the full-size PNGs to check details. For an update, compare with the current live gallery in the same order.
6. Deliver the five numbered PNGs in order, the review strip, and the spec. Record the target listing, locale, display and build. Upload only when authorized and verify the processed images and their order on the intended page.

[Example specification](examples/spec.json) · [Local setup](SETUP.md) · [Public composer used for device framing](https://github.com/rocketshiphq/appstore-screenshot-composer/tree/61ae7e57c2a1e2598943472e97d7bbafad675d66)
