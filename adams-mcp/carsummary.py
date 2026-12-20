"""Car model summary: structured readout of the open assembly/subsystem/template.
Car 模型摘要：会话内读取已打开的装配/子系统/模板，产出结构化摘要。

事实依据：
- Car 实体是 View 原生实体的 UDE 改造（hardpoint=point、construction_frame=marker、
  communicator=design variable、mount=part）；
- 枚举唯一全能路径 = 全量 'all' + 按台账前缀表归类（object_type 对 Car 特有实体 ValueError）；
- 装配/子系统用 msc.ADAMS.acar.model 的 Assembly.open/Subsystem 包装；
- 模板是裸 View Model，用模块级 get_descendants(全名, 'all')；
- communicator 匹配报告走 `acar files assembly info`（assembly_name 不带前导点）。
"""

from __future__ import annotations

import json
import re

CAR_SUMMARY_MARKER = "CAR_SUMMARY:"

# 前缀分类器（📖 adams_car/components.html 前缀表 + 台账 #175 ma[lrs]、#187 模板规则）：
# 常规 = 两字母 + 可选 l/r/s；特例：gra+3 字母几何、css（cs[s]）、loa/loacon。
_GEOM3 = {"arm", "cyl", "ell", "lin", "out"}
_PAT2 = re.compile(r"^([a-z]{2})([lrs])?_")


def classify_short(short: str) -> str:
    """按实体内置前缀表给短名归类（无前缀的退回前 3 字符）。"""
    if short.startswith("gra") and short[3:6] in _GEOM3:
        return "gra"
    if short.startswith("loacon"):
        return "loacon"
    if short.startswith("loa"):
        return "loa"
    if short.startswith("css"):
        return "css"
    m = _PAT2.match(short)
    return m.group(1) if m else short[:3]


def script_for(assembly_file: str | None) -> str:
    """生成会话内摘要采集脚本。assembly_file 为会话记录的模型文件（可能已过期，
    脚本内会与实际当前模型对账，不符则退回模板路径）。"""
    return _SCRIPT.replace("__ASSEMBLY_FILE__", json.dumps(assembly_file or ""))


# 会话内脚本：print("CAR_SUMMARY:" + json)。全部采集路径均来自台账实测。
_SCRIPT = r'''
import json, re

GEOM3 = {"arm","cyl","ell","lin","out"}
_pat2 = re.compile(r"^([a-z]{2})([lrs])?_")
def _cls(short):
    if short.startswith("gra") and short[3:6] in GEOM3: return "gra"
    if short.startswith("loacon"): return "loacon"
    if short.startswith("loa"): return "loa"
    if short.startswith("css"): return "css"
    m = _pat2.match(short)
    return m.group(1) if m else short[:3]

UNITS = {
    "length": ".mdi.length_s[.system_defaults.length+1]",
    "mass": ".mdi.mass_s[.system_defaults.mass+1]",
    "force": ".mdi.force_s[.system_defaults.force+1]",
    "time": ".mdi.time_s[.system_defaults.time+1]",
    "angle": ".mdi.angle_s[.system_defaults.angle+1]",
    "frequency": ".mdi.frequency_s[.system_defaults.frequency+1]",
}

CAP = {"hardpoints": 80, "parts": 60, "joints": 40, "comm": 200, "pv": 40, "classes": 40}

out = {"error": None}
try:
    m = Adams.getCurrentModel()
    out["model_full_name"] = m.full_name
    out["units"] = {}
    for k, expr in UNITS.items():
        try:
            out["units"][k] = str(Adams.evaluate_exp(expr))
        except Exception:
            pass

    # 装配路径：Assembly.open 与实际当前模型对账。
    # 两步：
    #  1. 会话记录的模型文件（open 时带 model 的路径；可能为空/过期）；
    #  2. 反查——`acar files assembly info` 落盘后解析 File Name 行
    #     （会话内手动打开装配时 session.model 为空，实测此时
    #     永远走 template 路径；实测该命令支持 file_name 落盘）。
    # **不要**拿当前模型名（带点/短名）直接 Assembly.open：实测会触发
    # Adams 层错误弹窗（Error 框）。
    from msc.ADAMS.acar.model import Assembly
    asm = None
    cand_names = [__ASSEMBLY_FILE__ or ""]
    if not asm and cand_names[0]:
        try:
            cand = Assembly.open(cand_names[0])
            if getattr(cand, "full_name", None) == m.full_name:
                asm = cand
        except Exception:
            pass
    if asm is None:
        try:
            import tempfile as _tmp
            _info = _tmp.gettempdir() + "/acar_asm_info_mcp.txt"
            _rc = Adams.execute_cmd(
                'acar files assembly info assembly_name=%s file_name="%s"'
                % ((m.full_name or "").strip("."), _info))
            if _rc == 0:
                _text = open(_info, encoding="utf-8", errors="replace").read()
                _mm = re.search(r"File\s+Name\s*:\s*(\S+)", _text)
                if _mm:
                    _path = _mm.group(1).strip()
                    # 两种引用形式都试（<acar_shared> 别名 / mdids URI）
                    _tries = [_path]
                    if _path.startswith("<") and ">" in _path:
                        _tries.append("mdids://" + _path[1:].replace(">", ""))
                    for _t in _tries:
                        try:
                            cand = Assembly.open(_t)
                            if getattr(cand, "full_name", None) == m.full_name:
                                asm = cand
                                break
                        except Exception:
                            continue
        except Exception:
            pass

    if asm is not None:
        out["path"] = "assembly"
        subs = []
        for s in asm.subsystems():
            node = {"name": s.name}
            for p in ("major_role", "minor_role", "variant", "file"):
                try:
                    node[p] = str(getattr(s, p))
                except Exception:
                    pass
            try:
                node["modified"] = bool(s.modified)
            except Exception:
                pass
            try:
                node["parts_count"] = len(s.Parts)
            except Exception:
                pass
            counts, samples = {}, {}
            try:
                for n in s.get_descendant_names("all"):
                    c = _cls(n.split(".")[-1])
                    counts[c] = counts.get(c, 0) + 1
                    if c not in samples:
                        samples[c] = n.split(".")[-1]
            except Exception:
                pass
            node["element_counts"] = counts
            node["element_samples"] = dict(list(samples.items())[:CAP["classes"]])
            # 硬点（ground 的 DesignPoints，台账 #182）
            try:
                g = s.Parts["ground"]
                hps = []
                for k in list(g.DesignPoints.keys()):
                    if not k.startswith("hp"):
                        continue
                    loc = None
                    try:
                        loc = list(g.DesignPoints[k].location)
                    except Exception:
                        pass
                    hps.append({"name": k, "location": loc})
                    if len(hps) >= CAP["hardpoints"]:
                        break
                node["hardpoints"] = hps
            except Exception:
                pass
            # 部件与质量（台账 #188）
            try:
                ps = []
                for k in list(s.Parts.keys())[:CAP["parts"]]:
                    mass = None
                    try:
                        mass = float(s.Parts[k].mass)
                    except Exception:
                        pass
                    ps.append({"name": k, "mass": mass})
                node["parts"] = ps
            except Exception:
                pass
            # 约束连接（台账 #189）
            try:
                js = []
                for k in list(s.Constraints.keys())[:CAP["joints"]]:
                    j = s.Constraints[k]
                    im = jm = None
                    try:
                        im = j.i_marker_name
                    except Exception:
                        pass
                    try:
                        jm = j.j_marker_name
                    except Exception:
                        pass
                    js.append({"name": k, "i_marker": im, "j_marker": jm})
                node["joints"] = js
            except Exception:
                pass
            # communicator 清单（载体=design variable，台账 #177）
            try:
                keys = list(s.DesignVariables.keys())
                node["communicators"] = {
                    "input": [k for k in keys if k.startswith("ci")][:CAP["comm"]],
                    "output": [k for k in keys if k.startswith("co")][:CAP["comm"]],
                }
            except Exception:
                pass
            # 参数变量样本（台账 #186：value 是列表）
            try:
                pvs = []
                for k in s.DesignVariables.keys():
                    if not k.startswith("pv"):
                        continue
                    v = None
                    try:
                        v = list(s.DesignVariables[k].value)
                    except Exception:
                        pass
                    pvs.append({"name": k, "value": v})
                    if len(pvs) >= CAP["pv"]:
                        break
                node["parameter_variables"] = pvs
            except Exception:
                pass
            subs.append(node)
        out["subsystems"] = subs
    else:
        # 模板路径：裸 View Model + 模块级枚举（台账 #191）。
        # asm 对账失败的原因要如实带出（装配没打开 / 名字对不上），
        # 而不是静默退回模板路径让调用方误判。
        out["path"] = "template"
        out["assembly_match_failed"] = True
        out["hint"] = (
            "Assembly.open 未能与当前模型对账（会话记录的模型文件可能为空/过期，"
            "或当前模型不是装配）。若当前确实是装配，用 adams_open(model=…) 打开，"
            "或在会话里执行 acar files assembly open 后重试。"
        )
        counts, samples = {}, {}
        try:
            from msc.ADAMS.acar.model import get_descendants
            for n in get_descendants(m.full_name, "all"):
                c = _cls(n.split(".")[-1])
                counts[c] = counts.get(c, 0) + 1
                if c not in samples:
                    samples[c] = n.split(".")[-1]
        except Exception:
            pass
        out["element_counts"] = counts
        out["element_samples"] = dict(list(samples.items())[:CAP["classes"]])
        for col in ("Parts", "DesignVariables", "Constraints", "Forces"):
            try:
                out["%s_count" % col.lower()] = len(getattr(m, col))
            except Exception:
                pass
        try:
            out["parts"] = list(m.Parts.keys())[:CAP["parts"]]
        except Exception:
            pass
except Exception as e:
    out["error"] = "%s: %s" % (type(e).__name__, e)

print("CAR_SUMMARY:" + json.dumps(out, ensure_ascii=False, default=str))
'''

# ---------------------------------------------------------------------------
# communicator 报告解析（`acar files assembly info communicator_report=yes` 的
# 文本输出，台账 #185/#190）
# ---------------------------------------------------------------------------

# 注意不带冒号：调用侧用 partition(":") 拆分后 key 已无冒号
_BLOCK_START = {
    "matched": "communicator matching name",
    "unmatched_input": "input communicator name",
    "unmatched_output": "output communicator name",
}

_KEY_MAP = {
    "input communicator name": "input_name",
    "output communicator name": "output_name",
    "located in": "located_in",
    "output from": "output_from",
    "class": "class",
    "to minor role": "to_minor_role",
    "matching name(s)": "matching_names",
    "in template": "in_template",
}


SUMMARY_LIMITS = {
    "element_counts_top": 15,
    "element_samples": 3,
    "hardpoints": 1,
    "parts": 1,
    "joints": 1,
    "communicators_per_direction": 3,
    "parameter_variables": 1,
    "communicator_report_entries": 5,
}


def summarize_payload(payload: dict) -> dict:
    """Return the compact, model-facing Car summary.

    The default detail='summary' keeps decision-level facts (units, subsystem
    roles, top element classes, a few examples, counts before trimming) and
    avoids the 100KB+ full dump. detail='full' keeps the original payload.
    This function is pure: it never touches an Adams session.
    """
    if not isinstance(payload, dict):
        return payload
    out = dict(payload)
    out["detail"] = "summary"
    out["summary_limits"] = dict(SUMMARY_LIMITS)
    out["summary_note"] = (
        "subsystems 已裁剪：element_counts 只取数量最多的 15 类，"
        "样本/硬点/部件/约束/communicator/参数变量仅留少量示例；"
        "summary_trimmed_from 是裁剪前列表长度。完整结构请用 detail=\"full\"。"
    )
    subs = out.get("subsystems")
    if isinstance(subs, list):
        compact = []
        for s in subs:
            if not isinstance(s, dict):
                continue
            n = {}
            for k in ("name", "major_role", "minor_role", "variant", "file",
                      "modified", "parts_count"):
                if k in s:
                    n[k] = s[k]
            ec = s.get("element_counts")
            if isinstance(ec, dict):
                top = sorted(ec.items(), key=lambda kv: (-kv[1], kv[0]))
                n["element_counts"] = dict(top[:SUMMARY_LIMITS["element_counts_top"]])
                n["element_counts_total_classes"] = len(ec)
                n["element_counts_truncated"] = len(ec) > SUMMARY_LIMITS["element_counts_top"]
            es = s.get("element_samples")
            if isinstance(es, dict):
                n["element_samples"] = dict(list(es.items())[:SUMMARY_LIMITS["element_samples"]])
            trimmed = {}
            for fld in ("hardpoints", "parts", "joints", "parameter_variables"):
                val = s.get(fld)
                if isinstance(val, list):
                    trimmed[fld] = len(val)
                    n[fld] = val[:SUMMARY_LIMITS[fld]]
            comm = s.get("communicators")
            if isinstance(comm, dict):
                trimmed["communicators"] = {
                    "input": len(comm.get("input") or []),
                    "output": len(comm.get("output") or []),
                }
                cap = SUMMARY_LIMITS["communicators_per_direction"]
                n["communicators"] = {
                    "input": list(comm.get("input") or [])[:cap],
                    "output": list(comm.get("output") or [])[:cap],
                }
            if trimmed:
                n["summary_trimmed_from"] = trimmed
            compact.append(n)
        out["subsystems"] = compact
    rep = out.get("communicator_report")
    if isinstance(rep, dict):
        counts = {}
        compact_rep = {}
        any_trunc = False
        cap = SUMMARY_LIMITS["communicator_report_entries"]
        for key, val in rep.items():
            if isinstance(val, list):
                counts[key] = len(val)
                compact_rep[key] = val[:cap]
                any_trunc = any_trunc or len(val) > cap
            else:
                compact_rep[key] = val
        out["communicator_report"] = compact_rep
        out["communicator_report_counts"] = counts
        out["communicator_report_truncated"] = any_trunc
    return out


def parse_report(text: str) -> dict:
    """把 communicator 报告文本解析成 {matched, unmatched_input, unmatched_output}。

    块以三类 "Name" 行起始，后续 "key: value" 行并入当前块；解析容忍空行与未知键。
    """
    out = {"matched": [], "unmatched_input": [], "unmatched_output": []}
    section = None
    cur = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("!"):
            if "matched communicators" in line.lower():
                section = "matched"
            elif "unmatched input communicators" in line.lower():
                section = "unmatched_input"
            elif "unmatched output communicators" in line.lower():
                section = "unmatched_output"
            cur = None
            continue
        if section is None or not line or ":" not in line:
            continue
        key, _, value = line.partition(":")
        key_l = key.strip().lower()
        value = value.strip()
        if key_l == _BLOCK_START.get(section, ""):
            cur = {"matching_name": value} if section == "matched" else {"name": value}
            out[section].append(cur)
            continue
        if cur is not None:
            mapped = _KEY_MAP.get(key_l)
            if mapped:
                cur[mapped] = value
    return out
