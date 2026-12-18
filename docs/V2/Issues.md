# V2 Issues

## 1. Duplicate stories in daily digests

When publishers use different headlines for the same event, the digest can repeat the story under the same ticker.

## 2. Ambiguous tickers distort sentiment analysis

Requiring an exact ticker match can admit unrelated headlines such as “CAT approves end to bus Route 5” while excluding relevant ones such as “Caterpillar raises guidance”.

## 3. Unsupported claims can pass validation (manual test issue 4)

**Open · High priority**

A test summary passed validation because it quoted real headlines, even though none supported its claims about an acquisition and a dividend increase. Such claims can reach readers in the daily digest.

## 4. Publisher aliases can inflate cluster scores

Counting `Kalkine` and `kalkine.ca` as separate publishers raised a story’s score from 2 to 3 points in testing. That extra point can push another story out of the top three.

## 5. Daily digest emails become cluttered as watchlists grow

As the email covers more tickers, readers have trouble finding a specific ticker and telling where its news ends and the next ticker’s news begins.
