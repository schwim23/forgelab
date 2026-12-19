# Google Cast receiver

`receiver/index.html` is the page a Chromecast or Google TV shows during a workout. The iPhone app sends it
what's on screen (`ios/ForgeLab/Data/TV.swift`). Without this setup the app has no Cast button; AirPlay to an
Apple TV works anyway.

Set it up once, with your own Google account:

1. **Host it:** put `index.html` somewhere public over HTTPS, such as GitHub Pages. The Forge Lab server
   won't do: it's only on the tailnet, and the Chromecast isn't.
2. **Register it:** in the [Google Cast SDK Developer Console](https://cast.google.com/publish) (a one-time
   fee), add a **Custom Receiver** with that address. You get an app ID like `ABCD1234`.
3. **Register your Chromecast:** while the receiver is unpublished, add the device's serial number in the
   same console, wait about 15 minutes, and restart the device.
4. **Build:** set `CAST_APP_ID = ABCD1234` in `ios/Config/Cast.xcconfig`, or in the git-ignored
   `ios/Team.xcconfig`, and install the app again. Allow local network access the first time you tap Cast.
