# Hambe for iPhone

A SwiftUI app (iOS 17 or later) for the projects and threads of the Hambe app on your laptop: read and write in threads, answer Hambe's
questions, start, stop and archive threads. Two tabs: Chats (web search and planning) and Projects (work on files). All work happens on the laptop, which must be on, awake and running Hambe.

```
iPhone app --Tailscale (encrypted)--> tailscale container --socket--> pi/phone/gateway.js --> pi-gui's hidden phone window --> Hambe's rules
```

## Once
1. Laptop: `hambe --phone-setup`, sign in to Tailscale with the link it shows. It prints the laptop's address.
2. iPhone: install Tailscale from the App Store, sign in with the same account.
3. Put the app on the iPhone (below).
4. Laptop: start Hambe (`hambe --app`, or `hambe --phone` for no window and no sleeping), then `hambe --pair`. Type the address and code in the app.

`hambe --unpair` shuts out every phone at once.

## Building and installing without a Mac or a paid account
GitHub's Macs build and test the app on every change (`.github/workflows/ios.yml`) and put `Hambe-unsigned.ipa` in the release `ios-latest`.
`python3 ios/tools/personalise.py Hambe-unsigned.ipa picture.png Hambe.ipa` puts your own picture in; that file stays on your laptop.
A free Apple ID signs an app for 7 days, so a tool on the laptop must install it again before that (for example Sideloop, in Docker).

## Limits
- No notifications while the app is closed: Apple allows those only with a paid account.
- One phone view at a time: two phones would share the same open thread.
- `ios/tools/mock.py` is a pretend laptop for the UI test; keep it in step with `pi/phone/gateway.js`.
