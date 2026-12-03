# CODM UID shape and length evidence

Research date: 2026-12-02. This note is documentation only: no sign-in, redemption submission, store call, CAPTCHA solving, or real UID was used.

## Question

`SKILL.md` said the in-game Player ID was "usually 16–19 digits", while Activision Support's promotion article says the UID is "20 digits or so in length". The question was which fixed length current agents should expect.

## Primary-source evidence

1. Activision Support's [Call of Duty: Mobile Promotions](https://support.activision.com/cod-mobile/articles/call-of-duty-mobile-promotions) article, dated 03/17/21, says: "Your UID is a long number, 20 digits or so in length, displayed below your nickname." That wording is approximate ("or so"), not an exact range or validation rule, and the article is from 2021.
2. Activision's current English CoD Mobile Help Center copy of [Where do I go to redeem a code?](https://activision.helpshift.com/hc/en/3-cod-mobile/faq/184-where-do-i-go-to-redeem-a-code/) says: "Your UID is displayed below your name." When fetched on 2026-12-02 it displayed "Last Updated: 896d" (about 2024-06-19). This English copy does not state a fixed digit count or range.
3. The localized Spanish, German and French copies still say approximately 20 digits in that same Help Center article: Spanish "de unos 20 dígitos", German "ungefähr 20 Zahlen", and French "environ 20 chiffres". Each also displayed a 896-day last-updated age when fetched on 2026-12-02. The localized copies agree with the older support article only on an approximation, not on an exact length.
4. The live official [Redemption Center](https://www.callofduty.com/redemption), retrieved on 2026-12-02 without entering or submitting anything, defines `#F_UID` as `type="number"` and its inline keyup handler removes non-digit characters. The input and page script have no `maxlength` or `pattern` attribute. The client-side `checkState()` and submit-click validation only test whether the UID, redeem-code and verification fields are non-empty; they do not enforce 16, 19, 20, or any other UID length.
5. Activision's 2022 official [Ghost operator promotion instructions](https://www.callofduty.com/blog/2022/10/call-of-duty-mobile-modern-warfare-II-vault-edition-ghost-operator-incentive) tell players to enter the UID "found in your Call of Duty: Mobile profile, under your username", corroborating the location but giving no length.

## Reconciliation

The primary sources support the shape — a numeric identifier displayed under the in-game name — but not an exact current length. Official support text repeatedly points to roughly 20 digits, yet always with approximate wording where a count is given; the English Help Center copy omits the count entirely, and the live redemption form does not enforce a length client-side. No official public evidence found in this research supports the repository's former 16–19 digit range. Server-side acceptance remains unknown because probing it would require submitting a redemption, which this research forbids.

## Safe rule for this repository

Treat the UID as an exact numeric string, not as a mathematical number or as a fixed-length value. Copy and preserve every digit exactly as supplied by the user; do not pad, truncate, round, reformat, guess, publish, or reject a UID because of its length. Length may be useful context for a human, but it is not a safe validation rule from the public evidence above.
