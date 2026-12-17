# Forge Lab logo: Kettle Ember

A kettlebell with a flame inside it. Chosen Dec 16 2026.

| Colour   | Hex       | Used for                        |
|----------|-----------|---------------------------------|
| Ember    | `#F2622A` | the flame                       |
| Amber    | `#FFB547` | the flame's core                |
| Charcoal | `#17181B` | icon background                 |
| Steel    | `#D9DDE3` | the kettlebell, on dark         |
| Ink      | `#1F2024` | the kettlebell, on light        |
| Cream    | `#F4F2EE` | light backgrounds               |

## Files

- `ios/`: iPhone app icon sources, 1024 × 1024. `AppIcon-1024.svg` is the normal icon (full-bleed
  square; iOS rounds the corners), `-dark` has a transparent background, `-tinted` is greyscale
  for the tinted Home Screen.
- `watchos/`: the Watch app icon and its 1024 PNG, for when there's a Watch target.
- `mark/`: the mark alone, for dark and light backgrounds.

The PNGs the app uses are in `ios/ForgeLab/Assets.xcassets/AppIcon.appiconset`. To redo them after
changing an SVG (`brew install librsvg`):

```bash
cd assets/logo/ios
for f in AppIcon-1024 AppIcon-1024-dark AppIcon-1024-tinted; do
  rsvg-convert -w 1024 -h 1024 $f.svg -o ../../../ios/ForgeLab/Assets.xcassets/AppIcon.appiconset/$f.png
done
```

The normal icon must have no alpha channel for the App Store. `rsvg-convert` always writes one,
so flatten it afterwards, e.g. with Pillow: `Image.open(p).convert("RGB").save(p)`.

The full set (lockups with the wordmark, tvOS icons and Top Shelf images) is in Mike's fitness
channel files and can be added later.
