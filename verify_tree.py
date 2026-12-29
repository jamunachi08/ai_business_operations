#!/usr/bin/env python3
"""Structural guard for ai_business_operations. Run before every push:  python3 verify_tree.py

Checks: required files, JSON validity, DocType folders (json + py + __init__),
controller class names, hooks targets resolve to real functions, whitelisted
endpoints exist, page assets, JS syntax (if node is available), and that
third-party product names never appear in shipped files.
"""

import ast
import json
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(ROOT, "ai_business_operations")
errors: list[str] = []


def err(msg):
	errors.append(msg)


def must(path):
	if not os.path.exists(os.path.join(ROOT, path)):
		err(f"missing: {path}")


for p in ["pyproject.toml", "README.md", "license.txt", "ai_business_operations/__init__.py", "ai_business_operations/hooks.py", "ai_business_operations/modules.txt",
	"ai_business_operations/patches.txt", "ai_business_operations/install.py", "ai_business_operations/public/js/ai_business_operations.bundle.js",
	"ai_business_operations/public/css/ai_business_operations.bundle.css", "ai_business_operations/translations/ar.csv"]:
	must(p)

# python syntax
for dirpath, _d, files in os.walk(APP):
	for f in files:
		fp = os.path.join(dirpath, f)
		if f.endswith(".py"):
			try:
				ast.parse(open(fp, encoding="utf-8").read(), fp)
			except SyntaxError as e:
				err(f"syntax: {fp}: {e}")
		if f.endswith(".json"):
			try:
				json.load(open(fp, encoding="utf-8"))
			except ValueError as e:
				err(f"json: {fp}: {e}")
	for d in _d:
		full = os.path.join(dirpath, d)
		if d not in ("public", "translations", "js", "css", "__pycache__") and "workspace" not in full and "public" not in full and not os.path.exists(os.path.join(full, "__init__.py")):
			err(f"package without __init__.py: {full}")

# doctypes
module = open(os.path.join(APP, "modules.txt")).read().strip().splitlines()[0]
mod_dir = os.path.join(APP, module.lower().replace(" ", "_"))
dt_dir = os.path.join(mod_dir, "doctype")
for name in sorted(os.listdir(dt_dir)):
	folder = os.path.join(dt_dir, name)
	if not os.path.isdir(folder) or name.startswith("__"):
		continue
	j = os.path.join(folder, f"{name}.json")
	py = os.path.join(folder, f"{name}.py")
	for p in (j, py, os.path.join(folder, "__init__.py")):
		if not os.path.exists(p):
			err(f"doctype file missing: {p}")
	if os.path.exists(j):
		d = json.load(open(j))
		if d.get("module") != module:
			err(f"{name}: module {d.get('module')!r} != {module!r}")
		if d["name"].lower().replace(" ", "_") != name:
			err(f"{name}: folder does not match name {d['name']}")
		fns = [f["fieldname"] for f in d["fields"]]
		if fns != d.get("field_order"):
			err(f"{name}: field_order mismatch")
		if len(fns) != len(set(fns)):
			err(f"{name}: duplicate fieldnames")
		for f in d["fields"]:
			if f["fieldtype"] in ("Link", "Table", "Dynamic Link", "Select") and f["fieldtype"] != "Select" and not f.get("options"):
				err(f"{name}.{f['fieldname']}: {f['fieldtype']} without options")
		if not d.get("istable") and not d.get("permissions"):
			err(f"{name}: no permissions")
		if os.path.exists(py):
			cls = d["name"].replace(" ", "")
			if f"class {cls}(" not in open(py).read():
				err(f"{name}: controller class {cls} not found")

# hooks targets
hooks_src = open(os.path.join(APP, "hooks.py")).read()
targets = {t for t in re.findall(r'"(ai_business_operations\.[a-z_.]+)"', hooks_src) if not t.endswith((".js", ".css"))}
for t in targets:
	mod, _, fn = t.rpartition(".")
	path = os.path.join(ROOT, *mod.split(".")) + ".py"
	if not os.path.exists(path):
		err(f"hooks target module missing: {t}")
		continue
	if not re.search(rf"^def {fn}\(", open(path).read(), re.M):
		err(f"hooks target function missing: {t}")

# JS frappe.call / alphax_ai.call targets
whitelisted = {}
for dirpath, _d, files in os.walk(APP):
	for f in files:
		if f.endswith(".py"):
			fp = os.path.join(dirpath, f)
			src = open(fp).read()
			mod = os.path.relpath(fp, ROOT)[:-3].replace(os.sep, ".")
			for m in re.finditer(r"@frappe\.whitelist\([^)]*\)\s*\ndef (\w+)", src):
				whitelisted[f"{mod}.{m.group(1)}"] = True
js_calls = set()
for dirpath, _d, files in os.walk(APP):
	for f in files:
		if f.endswith(".js"):
			src = open(os.path.join(dirpath, f)).read()
			for m in re.finditer(r'alphax_ai\.call\(\s*"([\w.]+)"', src):
				c = m.group(1)
				js_calls.add(c if c.startswith("ai_business_operations.") else "ai_business_operations.api." + c)
			for m in re.finditer(r'method:\s*(?:path \+ )?"(ai_business_operations\.[\w.]+)"', src):
				js_calls.add(m.group(1))
for c in sorted(js_calls):
	if c not in whitelisted:
		err(f"JS calls non-whitelisted method: {c}")

# pages
page_dir = os.path.join(mod_dir, "page")
for name in os.listdir(page_dir):
	folder = os.path.join(page_dir, name)
	if os.path.isdir(folder) and not name.startswith("__"):
		for ext in (".json", ".js"):
			if not os.path.exists(os.path.join(folder, name + ext)):
				err(f"page asset missing: {name}{ext}")

# JS syntax
node = shutil.which("node")
if node:
	for dirpath, _d, files in os.walk(APP):
		for f in files:
			if f.endswith(".js"):
				fp = os.path.join(dirpath, f)
				args = [node, "--check", fp]
				if f.endswith(".bundle.js"):
					args = [node, "--input-type=module", "--check"]
					r = subprocess.run(args, input=open(fp).read(), capture_output=True, text=True)
				else:
					r = subprocess.run(args, capture_output=True, text=True)
				if r.returncode:
					err(f"js syntax: {fp}: {r.stderr.strip()[:300]}")

# brand hygiene
BANNED = [r"trading engine", r"finscript", r"project_xhash", r"xhash"]
for dirpath, _d, files in os.walk(ROOT):
	if "/.git" in dirpath:
		continue
	for f in files:
		if f.endswith((".py", ".js", ".json", ".md", ".csv", ".css", ".txt", ".toml")) and f != "verify_tree.py":
			text = open(os.path.join(dirpath, f), encoding="utf-8", errors="ignore").read().lower()
			for b in BANNED:
				if re.search(b, text):
					err(f"third-party name '{b}' in {os.path.relpath(os.path.join(dirpath, f), ROOT)}")

if errors:
	print("verify_tree: FAILED")
	for e in errors:
		print("  -", e)
	sys.exit(1)
print(f"verify_tree: OK ({len(whitelisted)} whitelisted methods, {len(js_calls)} JS call targets, {len(targets)} hook targets)")
