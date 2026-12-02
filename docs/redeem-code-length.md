# CODM redeem-code length evidence

Research date: 2026-12-02. This note is documentation only: no sign-in, redemption submission, store call, or real UID was used.

## Question

A public Kirocomplo/CODM report said Activision documents a 12-character redemption code, while `SKILL.md` described Global codes as 10 uppercase letters/digits. The question was which fixed length is current and safe to encode.

## Primary-source evidence

1. Activision Support's [Call of Duty: Mobile Promotions](https://support.activision.com/cod-mobile/articles/call-of-duty-mobile-promotions) article, dated 03/17/21, instructs the player to "Enter your 12-character code" in the Call of Duty: Mobile Redemption Center.
2. Activision's CoD Mobile Help Center copy of [Where do I go to redeem a code?](https://activision.helpshift.com/hc/en/3-cod-mobile/faq/184-where-do-i-go-to-redeem-a-code/) gives the same instruction: "Enter your 12-character code." When fetched on 2026-12-02 it displayed "Last Updated: 896d" (about 2024-06-19).
3. The live official [Redemption Center](https://www.callofduty.com/redemption), retrieved on 2026-12-02 without submitting anything, exposes `#F_CDKEY` as a text input with no `maxlength` or `pattern` attribute. Its inline `checkState()` and submit-click validation only test whether the UID, redeem-code and verification fields are non-empty; they do not enforce 10, 12, or any other redeem-code length client-side.
4. The official Call of Duty: Mobile X account posted two current-season redemption replies on 2026-10-22. Activision's own [promotion rules](https://www.callofduty.com/mobile/OzunaGiveaway) identify `@playCODMobile` as the Call of Duty Mobile Twitter account:
   - <https://x.com/PlayCODMobile/status/2113345710557180147>: "Use code `VAMPIRES`" for Sparrowhawk — Moonlight Vengeance. `VAMPIRES` (8 characters).
   - <https://x.com/PlayCODMobile/status/2113345499151692113>: "Use code `WEREWOLVES`" for Minotaur — Pack Commander. `WEREWOLVES` (10 characters).
   The shortened link in those posts resolves to `https://www.callofduty.com/redemption` without needing a sign-in.

## Reconciliation

The 12-character statement is real Activision help text, but it is not a safe universal length rule for every code distributed for use at the current official Redemption Center. Current official @PlayCODMobile redemption posts use word codes of 8 and 10 characters, and the public redemption form does not impose a fixed client-side length. Server-side acceptance cannot be probed safely without submitting a code, so this research makes no claim about private server validation beyond the public evidence above.

## Safe rule for this repository

Do not hard-delete, skip, or lower a Global candidate solely because its length is not 10 or 12. Preserve and submit exactly the user-supplied/publicly posted code text with no added spaces, while still skipping codes explicitly marked Garena. Length may be recorded as evidence in a watcher, but it is not proof that a code is invalid.
