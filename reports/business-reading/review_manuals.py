"""Run one set of blind reviews. Never regrade an existing saved judgment."""
import argparse
from manuals import STUDY, OP, OD, load, save
from manual_records import items
from manual_judge import calibrate, judge
from reading_iteration import ReadingCallFailed
from review_binding import checked

SETS = {"v5": (OP, True), "openproject": (OP, False), "odoo": (OD, False)}


def review_path(name):
    return STUDY / f"{name}_blind_reviews.json"


def review(name):
    cases = items(*SETS[name])
    path = review_path(name)
    data = load(path) if path.exists() else {"records": {}, "batches": []}
    reviews = data["records"]
    checked({k: cases[k] for k in reviews}, reviews)
    # Shuffle by a digest including the complete answer. The model sees only
    # these anonymous keys and each scenario, expected answer, response and evidence.
    pending = sorted(cases.keys()-reviews.keys(), key=lambda k: cases[k]["digest"])
    def grade_batch(batch):
        keys = {f"q{i}": k for i,k in enumerate(batch, 1)}
        try:
            answers, calls = judge(f"review_{name}_{len(data['batches'])+1}",
                                   {alias: cases[k]["item"] for alias,k in keys.items()})
        except ReadingCallFailed as error:
            data.setdefault("failures", []).append({"keys": keys, "model_calls": error.attempts})
            save(path, data)
            if len(batch) == 1:
                raise
            mid = len(batch) // 2
            grade_batch(batch[:mid])
            grade_batch(batch[mid:])
            return
        for alias,k in keys.items():
            reviews[k] = dict(digest=cases[k]["digest"], **answers[alias])
        data["batches"].append({"keys": keys, "model_calls": calls})
        save(path, data)
    for i in range(0, len(pending), 9):
        grade_batch(pending[i:i+9])
    checked(cases, reviews)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sets", nargs="+", choices=SETS)
    options = parser.parse_args()
    calibrate()
    for name in options.sets:
        review(name)
