# Measurements

How good the answers are, and how many people one replica can serve.

## Answer quality

`backend/app/eval` asks 40 questions about six fictional documents (`corpus/`: two Word contracts
with the same sections and different values, work rules, a price list, 120 orders, a PDF manual).
The company is invented, so the model cannot know the answers. 32 questions have an answer in the
files; 8 sound as if they had one, and the app has to say that it does not know.

Result of one run on 2 January 2027, classic mode, `gpt-4o-mini`, no semantic ranker:

| Metric | Score | How it is scored |
|---|---|---|
| Fragments with the whole answer were found | 32 of 32 | fixed phrases |
| Answer has every expected value | 32 of 32 | fixed patterns |
| Admits that the documents do not say | 8 of 8 | exact sentence |
| Faithfulness | 0.98 | LLM judge |
| Context recall | 0.97 | LLM judge |
| Context precision | 0.83 | LLM judge |
| Answer relevancy | 0.79 | LLM judge |

Read it with care:

- The six files make only 50 fragments. Vector search looks at all of them and the model gets 8, so
  this says little about a library of thousands of fragments.
- The search settings were chosen on these same questions. The earlier ones (5 results, 5 vector
  neighbours) found the answer for 28 of 32.
- The patterns check values, not whole sentences. An answer with the right values and a wrong claim
  next to them, or with "not" before them, still counts. A right answer in other words ("5 years"
  for 60 months) does not. So read every answer that scores 0 before you blame a prompt.
- It covers neither the agent nor scanned or messy files.

```bash
cd backend
uv run python -m app.eval.runner                  # about 230 chat calls
uv run python -m app.eval.runner --compare v1 v2  # two or more prompt versions
uv run python -m app.eval.rated                   # export rated answers, no chat calls
```

Every evaluation run creates a search index of its own, `<your index>-eval-<8 characters>`, and
deletes it at the end. A run that is killed leaves it behind.

`--compare` does not pick a winner. Judge scores vary by about 0.02 between identical runs, so a
higher mean proves nothing. It lists the questions that each version lost and gained against the
first one, by expected values and by refusals. Found fragments are left out of the list, because
the search does not depend on the prompt. The means are printed for information only.

`app.eval.rated` helps to find new questions. It writes every answer that users rated up or down to
`app/eval/reports/rated_<timestamp>.json`, bad ones first, with the question, the file names and the
locations. It adds nothing to the evaluation: a person writes the expected answer and adds the
question to `golden_set.py`. **The file holds users' questions and answers, so do not commit or share
it.** Git ignores that folder.

## Load

`backend/loadtest` measures one backend replica with the 0.5 CPU and 1 GiB it gets in `infra/`.
Postgres, Redis, sign-in and streaming are real; the model and the search are stand-ins with a fixed
delay, so the numbers show what the app adds. Everybody asks three questions in one conversation.
With these delays the fastest possible answer takes 2.75 s. Median answer, on one laptop:

| People chatting at once | Agent (the default) | Classic mode |
|---|---|---|
| 10 | 2.8 - 3.0 s | 2.8 - 3.2 s |
| 20 | 3.8 s | 2.8 - 3.0 s |
| 40 | 7.2 - 7.6 s | 3.1 - 3.4 s |
| 80 | 12.2 - 13.2 s | 5.4 - 6.8 s |

No answer and no request for the document list failed. The ranges come from three runs on
2 January 2027; on other days classic mode took up to almost three times as long.

The limit is the CPU: roughly 115 ms per 100-token answer with the agent and 65 ms in classic mode,
counting everything the replica does meanwhile.
Terraform adds a replica at 20 requests at once, up to three. That number was set before this test,
and it fits: with the agent, 20 people wait about 1 s longer than the fastest possible and 40 people
4.5 to 5 s. Here the agent searches once per question; more searches cost more. Azure's own limits
(tokens per minute) are not part of this test.

```bash
docker compose -f backend/loadtest/compose.yml run --build --rm people            # the agent
docker compose -f backend/loadtest/compose.yml run --build --rm people --classic
docker compose -f backend/loadtest/compose.yml down -v
```
