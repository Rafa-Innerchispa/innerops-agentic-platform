#!/usr/bin/env python3
import json
import pymongo

db = pymongo.MongoClient("mongodb://127.0.0.1:27017/")["pcdoctor_swarm"]
col = db["ralfia_ops_tasks"]
for tid in ("ops_bc3da7f6642e", "ops_444b08483101"):
    doc = col.find_one({"task_id": tid}, {"_id": 0, "status": 1, "assignee": 1, "claim_token": 1, "lease_until": 1})
    print(tid, json.dumps(doc, default=str))
# dev session quick grep
for doc in col.find({"$or": [{"task_id": {"$regex": "c41ab878"}}, {"correlation_id": {"$regex": "c41ab878"}}]}, {"_id": 0, "task_id": 1, "status": 1}).limit(5):
    print("dev_hit", doc)