#!/usr/bin/env python3
"""
Skills Frontmatter Validation Script
Validates all skill files have proper YAML frontmatter with required fields.
"""

import os
import re
import yaml
import sys
from pathlib import Path
from typing import Dict, List, Tuple, Optional

def safe_print(text: str):
    """Print text, replacing non-ASCII characters."""
    try:
        print(text)
    except UnicodeEncodeError:
        print(text.encode('ascii', 'replace').decode('ascii'))

SKILLS_DIR = Path(__file__).parent.parent
REQUIRED_FIELDS = ["name", "description"]
OPTIONAL_FIELDS = ["license", "compatibility", "metadata", "allowed-tools", "version", "type", "changelog"]
VALID_LICENSES = ["MIT", "Apache-2.0", "CC-BY-4.0", "BSD-3-Clause"]
KNOWN_TOOLS = {
    "read", "write", "edit", "bash", "glob", "grep", "task", "webfetch", "websearch",
    "python", "read_rss", "fetch_webpage", "web_search", "pdf_manager", "xlsx_manager",
    "pptx_manager", "docx_manager", "run_python", "run_python_file", "install_package",
    "python_execution",
    "file_manager", "save_memory", "load_memory", "delete_memory",
    "get_weather", "load_skill", "read_skill_resource", "run_skill_script",
    "screenshot", "read_image", "excel_export", "browser_action"
}
# 歷史相容別名：仍可解析（tools/__init__.py 墊片），但新 skill 不得使用
DEPRECATED_TOOLS = {"bash", "python_execution"}

def extract_frontmatter(content: str) -> Tuple[Optional[Dict], str]:
    """Extract YAML frontmatter from markdown content."""
    if not content.startswith("---"):
        return None, content
    
    end_idx = content.find("\n---", 3)
    if end_idx == -1:
        return None, content
    
    fm_text = content[3:end_idx].strip()
    try:
        fm = yaml.safe_load(fm_text)
        return fm, content[end_idx + 4:]
    except yaml.YAMLError as e:
        return {"_parse_error": str(e)}, content

def validate_skill(filepath: Path) -> List[str]:
    """Validate a single skill file. Returns list of errors/warnings."""
    errors = []
    warnings = []
    
    content = filepath.read_text(encoding="utf-8")
    fm, body = extract_frontmatter(content)
    
    if fm is None:
        errors.append("[ERROR] Missing frontmatter (no --- delimiter)")
        return errors
    
    if "_parse_error" in fm:
        errors.append(f"[ERROR] YAML parse error: {fm['_parse_error']}")
        return errors
    
    # Required fields
    for field in REQUIRED_FIELDS:
        if field not in fm:
            errors.append(f"[ERROR] Missing required field: {field}")
        elif not fm[field] or (isinstance(fm[field], str) and not fm[field].strip()):
            errors.append(f"[ERROR] Empty required field: {field}")
    
    # Description length
    if "description" in fm and isinstance(fm["description"], str):
        if len(fm["description"]) > 1024:
            warnings.append(f"[WARN] description exceeds 1024 chars ({len(fm['description'])})")
    
    # License
    if "license" in fm:
        if fm["license"] not in VALID_LICENSES:
            warnings.append(f"[WARN] Non-standard license: {fm['license']} (expected: {VALID_LICENSES})")
    else:
        warnings.append("[WARN] Missing license (recommend: MIT)")
    
    # Compatibility
    if "compatibility" in fm:
        if not isinstance(fm["compatibility"], list):
            warnings.append("[WARN] compatibility should be a list")
    else:
        warnings.append("[WARN] Missing compatibility (recommend: ['opencode>=1.0'])")
    
    # Allowed tools
    if "allowed-tools" in fm:
        if not isinstance(fm["allowed-tools"], list):
            warnings.append("[WARN] allowed-tools should be a list")
        else:
            unknown = [t for t in fm["allowed-tools"] if t not in KNOWN_TOOLS]
            if unknown:
                warnings.append(f"[WARN] Unknown tools in allowed-tools: {unknown}")
            deprecated = [t for t in fm["allowed-tools"] if t in DEPRECATED_TOOLS]
            if deprecated:
                warnings.append(f"[WARN] Deprecated tools in allowed-tools (use run_python/run_python_file instead): {deprecated}")
    else:
        warnings.append("[WARN] Missing allowed-tools")
    
    # Metadata
    if "metadata" in fm:
        if not isinstance(fm["metadata"], dict):
            warnings.append("[WARN] metadata should be a dict")
        elif "version" not in fm["metadata"]:
            warnings.append("[WARN] metadata.version recommended")
    else:
        warnings.append("[WARN] Missing metadata (recommend: {version: 'x.y'})")
    
    # Version (top-level)
    if "version" in fm and "metadata" in fm and "version" in fm["metadata"]:
        if str(fm["version"]) != str(fm["metadata"]["version"]):
            warnings.append(f"[WARN] version mismatch: top={fm['version']} metadata={fm['metadata']['version']}")
    
    # Check if body has substantial content
    if len(body.strip()) < 50:
        warnings.append("[WARN] Body content very short (< 50 chars)")
    
    return errors + warnings

def main():
    skill_files = list(SKILLS_DIR.rglob("*.md"))
    # Exclude templates, references, changelog, scripts and README
    skill_files = [f for f in skill_files 
                   if "templates" not in f.parts 
                   and "references" not in f.parts
                   and "changelog" not in f.parts
                   and "scripts" not in f.parts
                   and f.name != "README.md"
                   and not f.name.startswith(".")]
    
    safe_print(f"[SCAN] Validating {len(skill_files)} skill files...\n")
    
    all_errors = 0
    all_warnings = 0
    results = {}
    
    for f in sorted(skill_files):
        rel = f.relative_to(SKILLS_DIR)
        issues = validate_skill(f)
        errors = [i for i in issues if i.startswith("[ERROR]")]
        warns = [i for i in issues if i.startswith("[WARN]")]
        
        if errors or warns:
            results[str(rel)] = {"errors": errors, "warnings": warns}
            all_errors += len(errors)
            all_warnings += len(warns)
            status = "FAIL" if errors else "WARN"
            safe_print(f"[{status}] {rel}")
            for e in errors:
                safe_print(f"   {e}")
            for w in warns:
                safe_print(f"   {w}")
        else:
            safe_print(f"[OK] {rel}")
    
    safe_print(f"\n{'='*50}")
    safe_print(f"Summary: {len(skill_files)} files, {all_errors} errors, {all_warnings} warnings")
    
    if all_errors > 0:
        safe_print("\n[FAIL] VALIDATION FAILED")
        sys.exit(1)
    elif all_warnings > 0:
        safe_print("\n[WARN] VALIDATION PASSED WITH WARNINGS")
        sys.exit(0)
    else:
        safe_print("\n[OK] ALL CHECKS PASSED")
        sys.exit(0)

if __name__ == "__main__":
    main()