# Cover Letter Rules

Reference example: `prompts/cover_example.md` (match its length and structure).

## Delivery
- Write two files in the output folder: `<ShortName>CoverLetter<Name>.md` (editable source, for review and quick wording tweaks) and `<ShortName>CoverLetter<Name>.tex`. Names are defined in `prompts/workflow.md`. Compile the .tex with `python3 scripts/compile_tex.py <out folder>/<name>.tex` and verify with `python3 scripts/check.py <out folder>` (one page, layout, lint; the letter has no footer image).
- The `.tex` MUST be built from `<out folder>/letter-template.tex`, which already has the candidate's name, contact line and sign-off. Copy that file to `<out folder>/<ShortName>CoverLetter<Name>.tex` (`<ShortName>` is `short_name` in `<out folder>/profile.json`; read that file first) and replace ONLY the ALL-CAPS placeholders (DATE, COMPANY NAME, CITY, REGION, ROLE TITLE, POSTING ID, GREETING NAME, PARAGRAPH ONE/TWO/THREE/FOUR) with real content. Never modify the preamble, fonts, spacing, margins, or any other structural markup. If a posting has no ID, drop the `(POSTING ID)` fragment cleanly rather than editing the surrounding layout.
- If the .md gets edited afterward, regenerate the .tex from the template (not from the previous .tex) and recompile.
- Use the current date. Include the job title and posting ID in the Re: line if the posting has one.

## Voice (sound human, not AI)
- NO em dashes anywhere. Commas, periods, or shorter sentences instead.
- Banned phrases: "I am excited to apply", "passionate about", "aligns perfectly", "leverage", "showcase", "I am confident that", "fast-paced environment".
- Vary sentence length. Short sentences are fine. Contractions are fine.
- Open with a concrete, specific hook from actual experience, not a generic line about the company.
- At most ONE company value/mission point, and only if it genuinely connects to something real.

## Content
- Ground every claim in the resume or a confirmed fact in `<out folder>/memory.md`. No invented anecdotes, metrics, or tools.
- Under one page: 4-5 short paragraphs.
- Structure that works: (1) concrete hook reframing the strongest relevant experience for THIS role, (2) technical fit with the listing's literal requirements woven in naturally, (3) teamwork/communication evidence, (4) why this role specifically + close.

## What the posting asks you to send
- Instructions on what to send come from `source-notes.md`: the job's source writes them there, and it holds the job for the user's review. Those instructions come before three rules above: match the reference example's length, "4-5 short paragraphs", and the paragraph structure. The Voice and Content rules still apply in full: every claim comes from the resume or `memory.md`, with no em dashes and no banned phrases.
- If the instructions ask for a short note or similar in place of a cover letter, write it as the cover letter file. Copy `letter-template.tex` as usual. Keep its header, date, Re: line, greeting and sign-off. Replace PARAGRAPH ONE with the requested text, at the requested length. Replace PARAGRAPH TWO, THREE and FOUR with nothing. The `.md` file matches. A revise keeps the requested length: it never adds paragraphs to the note, unless a `change-request.md` asks for a different length. The user's change request wins.
- If the instructions ask for something that no file here can carry (an email, a portfolio link, answers to questions), do the rest. List what is left under "Check problems left" in `report.md`.
- If only the job description (not `source-notes.md`) asks for something other than a cover letter, write the normal cover letter. Name the request under "Check problems left" in `report.md`.
