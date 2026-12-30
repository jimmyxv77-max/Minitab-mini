import hashlib
import io
import os
import re
import zipfile

import matplotlib

matplotlib.use("Agg")
from matplotlib import font_manager
from matplotlib.font_manager import FontProperties
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle
import matplotlib.pyplot as plt
from matplotlib.transforms import blended_transform_factory
import numpy as np
import pandas as pd
from scipy import stats
import streamlit as st

st.set_page_config(
    page_title="Online Inspection SPC & Process Capability System",
    layout="wide",
)

DPI_STD = 170
DPI_HD = 300


# ==================== 字体与配色配置 ====================
def _resolve_cjk_font():
  base_dir = os.path.dirname(os.path.abspath(__file__))
  bundled_candidates = [
      os.path.join(base_dir, "NotoSansCJKsc-Regular.otf"),
      os.path.join(base_dir, "NotoSansCJK-Regular.ttc"),
      os.path.join(base_dir, "fonts", "NotoSansSC-Regular.ttf"),
      os.path.join(base_dir, "fonts", "NotoSansCJKsc-Regular.otf"),
      os.path.join(base_dir, "fonts", "NotoSansCJK-Regular.ttc"),
      os.path.join(base_dir, "fonts", "wqy-microhei.ttc"),
      os.path.join(base_dir, "fonts", "simhei.ttf"),
      os.path.join(base_dir, "fonts", "msyh.ttc"),
  ]
  system_candidates = [
      "C:/Windows/Fonts/msyh.ttc",
      "C:/Windows/Fonts/simhei.ttf",
      "C:/Windows/Fonts/simsun.ttc",
      "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
      "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
      "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
      "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
      "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
      "/usr/share/fonts/truetype/arphic/uming.ttc",
      "/System/Library/Fonts/PingFang.ttc",
  ]
  candidates = bundled_candidates + system_candidates

  scan_dirs = [
      os.path.join(base_dir, "fonts"),
      "/usr/share/fonts",
      "/usr/local/share/fonts",
  ]
  for sdir in scan_dirs:
    if os.path.isdir(sdir):
      for root, _, files in os.walk(sdir):
        for fn in sorted(files):
          low = fn.lower()
          if low.endswith((".ttf", ".ttc", ".otf")) and any(
              k in low
              for k in (
                  "cjk",
                  "noto",
                  "wqy",
                  "msyh",
                  "simhei",
                  "simsun",
                  "pingfang",
                  "sc",
              )
          ):
            p = os.path.join(root, fn)
            if p not in candidates:
              candidates.append(p)

  for path in candidates:
    if os.path.exists(path):
      try:
        font_manager.fontManager.addfont(path)
        prop = FontProperties(fname=path)
        fam_name = prop.get_name()
        existing = [
            f for f in plt.rcParams.get("font.sans-serif", []) if f != fam_name
        ]
        plt.rcParams["font.sans-serif"] = [
            fam_name,
            "Microsoft YaHei",
            "SimHei",
            "Noto Sans CJK SC",
            "WenQuanYi Micro Hei",
            "DejaVu Sans",
        ] + existing
        plt.rcParams["axes.unicode_minus"] = False
        return prop
      except Exception:
        continue

  plt.rcParams["font.sans-serif"] = ["DejaVu Sans"]
  plt.rcParams["axes.unicode_minus"] = False
  return FontProperties()


FONT_PROP = _resolve_cjk_font()

BATCH_COLORS = [
    "#1F64B8",
    "#D96B27",
    "#2A8C6A",
    "#6B5CA5",
    "#2B8A9E",
    "#B8862D",
    "#4B6584",
    "#8C5843",
]
BATCH_EDGE_COLORS = [
    "#154887",
    "#A64E18",
    "#1D664C",
    "#4E417D",
    "#1E6473",
    "#87611D",
    "#354961",
    "#633D2E",
]

MUTED_CHANNEL_HEX = [
    "#1F64B8",
    "#A62626",
    "#2B8A3E",
    "#7B4B94",
    "#5C6773",
    "#C87D20",
    "#1B7A8C",
    "#8B3A3A",
    "#3D6B99",
    "#6E5687",
    "#4F772D",
    "#B5651D",
    "#2E6F95",
    "#7A5C38",
    "#52796F",
    "#8C4A6E",
    "#3A5A78",
    "#9E6B2B",
    "#4A6FA5",
    "#6C757D",
]


def _get_distinct_palette(n):
  if n <= 0:
    return []
  base_n = len(MUTED_CHANNEL_HEX)
  if n <= base_n:
    return [MUTED_CHANNEL_HEX[i] for i in range(n)]

  out = [MUTED_CHANNEL_HEX[i % base_n] for i in range(base_n)]
  extra_n = n - base_n
  for k in range(extra_n):
    t_pos = (k + 0.5) / max(extra_n, 1)
    hue = (t_pos * 0.78) % 1.0
    sat = 0.58 if (k % 2 == 0) else 0.48
    val = 0.68 if (k % 3 == 0) else 0.76
    rgba = matplotlib.colors.hsv_to_rgb((hue, sat, val))
    out.append(matplotlib.colors.to_hex(rgba))
  return out


def _get_batch_palette(n):
  if n <= 0:
    return []
  if n <= len(BATCH_COLORS):
    return BATCH_COLORS[:n]
  return _get_distinct_palette(n)


# ==================== 批次识别、检测时间提取与排序调序 ====================
_BATCH_ROLL_PATTERNS = [
    re.compile(
        r"(?<![A-Za-z0-9])([A-Za-z]{1,6}\d{2,6}(?:[-_][A-Za-z0-9]{1,6})?)(?![A-Za-z0-9])"
    ),
    re.compile(
        r"([A-Za-z0-9\-_]+批[次号]?[\-_]?[A-Za-z0-9]*卷?[A-Za-z0-9]*)",
        flags=re.IGNORECASE,
    ),
]

_TIME_COL_KEYWORDS = (
    "时间",
    "time",
    "日期",
    "date",
    "timestamp",
    "dt",
    "时刻",
    "采集",
)


def shorten_batch_label(label):
  text = str(label).strip()
  text = re.sub(r"^批次\s*[:：]\s*", "", text)
  text = re.sub(r"\s*\(shift@\d{2}h\)$", "", text, flags=re.IGNORECASE)
  text = re.sub(r"^\d{4}-(\d{2}-\d{2}\s+\d{2}:\d{2}).*$", r"\1", text)
  return text.strip()


def format_stacked_batch_label(label, shorten=True, strip_date_prefix=False):
  """将批次标签精简为短刻度；开启日期分组条时去掉重复日期前缀。"""
  raw = shorten_batch_label(label) if shorten else str(label).strip()
  m = re.match(
      r"^(\d{2}-\d{2})\s+(\d{2}):(\d{2})(?:\s*\+\s*(\d+)\s*[hH])?$", raw
  )
  if m:
    date_part, hh_str, mm_str, step_h = m.groups()
    hour_short = str(int(hh_str)) if mm_str == "00" else f"{int(hh_str)}:{mm_str}"
    time_short = f"{hour_short}+{step_h}h" if step_h else hour_short
    if strip_date_prefix:
      return time_short
    return f"{date_part}\n{time_short}"

  m2 = re.match(r"^(.+?)\s+(\+\s*\d+\s*[hH])$", raw)
  if m2:
    base_p = m2.group(1).strip()
    step_p = re.sub(r"\s+", "", m2.group(2))
    if strip_date_prefix:
      base_p = re.sub(r"^\d{4}-\d{2}-\d{2}\s*", "", base_p)
      base_p = re.sub(r"^\d{2}-\d{2}\s*", "", base_p)
      m_h = re.match(r"^(\d{2}):(\d{2})$", base_p)
      if m_h:
        base_p = (
            str(int(m_h.group(1)))
            if m_h.group(2) == "00"
            else f"{int(m_h.group(1))}:{m_h.group(2)}"
        )
    return f"{base_p}{step_p}"

  if strip_date_prefix:
    raw = re.sub(r"^\d{4}-\d{2}-\d{2}\s*", "", raw)
    raw = re.sub(r"^\d{2}-\d{2}\s*", "", raw)
  return raw


def _extract_date_group_key(batch_label):
  """提取父级日期/星期分组键。"""
  s = str(batch_label).strip()
  m_full = re.search(r"(\d{4}-\d{2}-\d{2})", s)
  if m_full:
    d_str = m_full.group(1)
    ts = pd.to_datetime(d_str, errors="coerce")
    if pd.notna(ts):
      return d_str, f"{ts.strftime('%a')} {d_str[5:]}"
    return d_str, d_str[5:]
  m_short = re.search(r"(?<!\d)(\d{2}-\d{2})(?!\d)", s)
  if m_short:
    md = m_short.group(1)
    return md, md
  return None, None


def extract_batch_from_filename(filename):
  stem = os.path.splitext(str(filename))[0].strip()
  if not stem:
    return "未知批次", "", False

  roll_m = re.search(
      r"(?:[\-_]+)(单干|双干|A面|B面|正极|负极|(?:卷|ROLL|R)\s*\d+)$",
      stem,
      flags=re.IGNORECASE,
  )
  roll_tag = roll_m.group(1).strip() if roll_m else ""

  for pat in _BATCH_ROLL_PATTERNS:
    m = pat.search(stem)
    if m:
      matched = m.group(1).strip("-_")
      return matched.upper(), roll_tag, True

  tokens = [tok for tok in re.split(r"[\s_\-]+", stem) if tok]
  num_tokens = [tok for tok in tokens if re.search(r"\d", tok)]
  if len(num_tokens) >= 1:
    non_date_num = [tok for tok in num_tokens if not re.fullmatch(r"\d{8}", tok)]
    if non_date_num:
      return non_date_num[0].upper(), roll_tag, True

  return stem, roll_tag, False


def _natural_batch_sort_key(batch_label):
  s = str(batch_label).strip().upper()
  m = re.match(r"^([A-Z]+)(\d+)(?:[-_](\d+))?$", s)
  if m:
    prefix, main_num, sub_num = m.groups()
    return (0, prefix, int(main_num), int(sub_num) if sub_num else 0, s)
  parts = [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", s) if x]
  return (1, "", 0, 0, parts)


def _find_time_columns(df):
  matched_cols = []
  for col in df.columns:
    col_str = str(col).strip().lower()
    if any(k in col_str for k in _TIME_COL_KEYWORDS):
      matched_cols.append(col)
  return matched_cols


def _detect_datetime_column(df, preferred_col=None):
  candidates = []
  if preferred_col and preferred_col in df.columns:
    candidates.append(preferred_col)
  for c in _find_time_columns(df):
    if c not in candidates:
      candidates.append(c)

  for col in candidates:
    parsed = pd.to_datetime(df[col], errors="coerce")
    if parsed.notna().sum() >= max(1, int(len(df) * 0.3)):
      return col, parsed

  for col in df.columns:
    if col in (
        "Row_Index",
        "File_Row",
        "Source_Batch",
        "_Source_File_",
        "_Batch_ID_",
    ):
      continue
    if df[col].dtype == object or str(df[col].dtype).startswith("string"):
      parsed = pd.to_datetime(df[col], errors="coerce")
      if parsed.notna().sum() >= max(2, int(len(df) * 0.7)):
        return col, parsed
  return None, None


def _extract_batch_time_summary(df_sub, preferred_col=None):
  det_col, parsed = _detect_datetime_column(df_sub, preferred_col=preferred_col)
  if det_col is None or parsed is None:
    return None, None, None, None
  valid_dt = parsed.dropna()
  if valid_dt.empty:
    return det_col, None, None, None
  return (
      det_col,
      valid_dt.min(),
      valid_dt.max(),
      pd.Timestamp(np.mean(valid_dt.astype("int64"))),
  )


def _assign_bucket_labels(
    dt_series, bucket_mode, shift_start_hour=7, fallback_label="未匹配时间"
):
  s_dt = pd.to_datetime(dt_series, errors="coerce")
  out = pd.Series([fallback_label] * len(s_dt), index=s_dt.index, dtype=object)
  valid = s_dt.notna()
  if not valid.any():
    return out

  v_dt = s_dt[valid]
  if bucket_mode == "hour":
    labels = v_dt.dt.strftime("%Y-%m-%d %H:00")
  elif bucket_mode in ("2h", "4h", "6h", "12h"):
    step_h = int(bucket_mode[:-1])
    floored = v_dt.dt.floor(f"{step_h}h")
    labels = floored.dt.strftime("%Y-%m-%d %H:00") + f"+{step_h}h"
  elif bucket_mode == "day_shift":
    shifted = v_dt - pd.Timedelta(hours=int(shift_start_hour))
    labels = (
        shifted.dt.strftime("%Y-%m-%d")
        + f" (shift@{int(shift_start_hour):02d}h)"
    )
  else:
    labels = v_dt.dt.strftime("%Y-%m-%d")

  out.loc[valid] = labels.to_numpy(dtype=object)
  return out


def _sort_and_adjust_batches(
    batch_items,
    prefix_key,
    lang="zh",
    time_anchor="min",
):
  all_time_cols = []
  for it in batch_items:
    for tc in _find_time_columns(it["df"]):
      if tc not in all_time_cols:
        all_time_cols.append(tc)

  exp_title = (
      "批次检测时间与展示顺序调整"
      if lang == "zh"
      else "Batch Time & Display Order"
  )
  with st.sidebar.expander(exp_title, expanded=False):
    chosen_t_col = (
        st.selectbox(
            "检测时间列" if lang == "zh" else "Detection Time Column",
            options=all_time_cols,
            index=0,
            key=f"{prefix_key}_det_time_col",
        )
        if all_time_cols
        else None
    )
    anchor_opt = (
        st.radio(
            "排序时间基准" if lang == "zh" else "Time Anchor",
            options=["min", "mean", "max"],
            horizontal=True,
            format_func=lambda x: {
                "min": ("最早检测时间" if lang == "zh" else "Earliest"),
                "mean": ("平均检测时间" if lang == "zh" else "Mean"),
                "max": ("最晚检测时间" if lang == "zh" else "Latest"),
            }[x],
            key=f"{prefix_key}_time_anchor",
        )
        if all_time_cols
        else time_anchor
    )
    return _render_time_and_order_controls(
        batch_items=batch_items,
        prefix_key=prefix_key,
        lang=lang,
        time_anchor=anchor_opt,
        preferred_col=chosen_t_col,
        in_expander=True,
    )


def _render_time_and_order_controls(
    batch_items,
    prefix_key,
    lang="zh",
    time_anchor="min",
    preferred_col=None,
    in_expander=True,
):
  raw_meta = {}
  for item in batch_items:
    lbl = str(item["label"])
    t_col, t_min, t_max, t_mean = _extract_batch_time_summary(
        item["df"], preferred_col=preferred_col
    )
    base_dt = (
        t_min
        if time_anchor == "min"
        else (t_max if time_anchor == "max" else t_mean)
    )
    raw_meta[lbl] = {
        "time_col": t_col,
        "t_min": t_min,
        "t_max": t_max,
        "base_dt": base_dt,
    }

  def _default_key(it):
    lbl = str(it["label"])
    b_dt = raw_meta[lbl]["base_dt"]
    if b_dt is not None and pd.notna(b_dt):
      return (0, b_dt.timestamp(), _natural_batch_sort_key(lbl))
    return (1, float("inf"), _natural_batch_sort_key(lbl))

  default_sorted_items = sorted(batch_items, key=_default_key)
  default_order_labels = [str(it["label"]) for it in default_sorted_items]

  st.caption(
      "默认按检测时间升序；若无时间列则按批次号自然排序（如 J0003 在 J0005 前）。可手动调整批次时间或上下移动顺序："
      if lang == "zh"
      else (
          "Sorted by test timestamp by default (fallback to natural batch"
          " order); adjust time offset or reorder below:"
      )
  )

  effective_dt_map = {}
  show_offsets = len(default_order_labels) <= 30
  if not show_offsets:
    st.caption(
        f"当前共 {len(default_order_labels)} 个时间桶，已折叠逐桶偏移输入以保持侧边栏流畅（仍按检测时间自动升序）。"
        if lang == "zh"
        else f"{len(default_order_labels)} buckets active; per-bucket offset inputs hidden for speed."
    )

  for lbl in default_order_labels:
    info = raw_meta[lbl]
    base_dt = info["base_dt"]
    if show_offsets:
      t_min_s = (
          info["t_min"].strftime("%Y-%m-%d %H:%M:%S")
          if info["t_min"] is not None and pd.notna(info["t_min"])
          else ("无时间列" if lang == "zh" else "No Time Col")
      )
      t_max_s = (
          info["t_max"].strftime("%Y-%m-%d %H:%M:%S")
          if info["t_max"] is not None and pd.notna(info["t_max"])
          else ""
      )
      time_range_hint = (
          f"{t_min_s} ~ {t_max_s}"
          if t_max_s and t_max_s != t_min_s
          else t_min_s
      )
      c_lbl, c_off = st.columns([1.45, 1.0])
      c_lbl.markdown(
          f"**{lbl}**  \n<span style='font-size:11.5px;opacity:0.8;'>{time_range_hint}</span>",
          unsafe_allow_html=True,
      )
      offset_min = c_off.number_input(
          "时间偏移(分)" if lang == "zh" else "Offset (min)",
          min_value=-10080.0,
          max_value=10080.0,
          value=0.0,
          step=5.0,
          key=f"{prefix_key}_toff_{lbl}",
      )
      effective_dt_map[lbl] = (
          base_dt + pd.Timedelta(minutes=float(offset_min))
          if (base_dt is not None and pd.notna(base_dt))
          else None
      )
    else:
      effective_dt_map[lbl] = (
          base_dt if (base_dt is not None and pd.notna(base_dt)) else None
      )

  order_key = f"{prefix_key}_custom_order"
  if order_key not in st.session_state or set(
      st.session_state[order_key]
  ) != set(default_order_labels):
    st.session_state[order_key] = list(default_order_labels)

  if st.button(
      "按调整后检测时间重排" if lang == "zh" else "Sort by Adjusted Time",
      key=f"{prefix_key}_btn_sort_by_time",
      use_container_width=True,
  ):
    st.session_state[order_key] = sorted(
        default_order_labels,
        key=lambda l: (
            (0, effective_dt_map[l].timestamp(), _natural_batch_sort_key(l))
            if effective_dt_map.get(l) is not None
            and pd.notna(effective_dt_map[l])
            else (1, float("inf"), _natural_batch_sort_key(l))
        ),
    )
    st.rerun()

  cur_order = list(st.session_state[order_key])
  if len(cur_order) <= 30:
    for idx_o, b_lbl in enumerate(cur_order):
      r1, r2, r3 = st.columns([2.2, 0.65, 0.65])
      eff_str = (
          effective_dt_map[b_lbl].strftime("%m-%d %H:%M")
          if effective_dt_map.get(b_lbl) is not None
          and pd.notna(effective_dt_map[b_lbl])
          else ("顺位兜底" if lang == "zh" else "Order Fallback")
      )
      r1.markdown(f"{idx_o + 1}. **{b_lbl}** `({eff_str})`")
      if r2.button(
          "↑",
          key=f"{prefix_key}_up_{b_lbl}_{idx_o}",
          disabled=(idx_o == 0),
          use_container_width=True,
      ):
        cur_order[idx_o - 1], cur_order[idx_o] = (
            cur_order[idx_o],
            cur_order[idx_o - 1],
        )
        st.session_state[order_key] = cur_order
        st.rerun()
      if r3.button(
          "↓",
          key=f"{prefix_key}_dn_{b_lbl}_{idx_o}",
          disabled=(idx_o == len(cur_order) - 1),
          use_container_width=True,
      ):
        cur_order[idx_o + 1], cur_order[idx_o] = (
            cur_order[idx_o],
            cur_order[idx_o + 1],
        )
        st.session_state[order_key] = cur_order
        st.rerun()

  final_order = list(st.session_state[order_key])
  item_by_label = {str(it["label"]): it for it in batch_items}
  ordered_items = [item_by_label[l] for l in final_order if l in item_by_label]

  for lbl in final_order:
    raw_meta[lbl]["effective_dt"] = effective_dt_map.get(lbl)
    raw_meta[lbl]["display_rank"] = final_order.index(lbl) + 1

  return ordered_items, raw_meta


def _assign_batches_to_df(
    df_target,
    mode_choice,
    manual_logic_choice,
    file_custom_names=None,
    time_col=None,
    time_ranges_cfg=None,
    default_fallback_label="Batch_1",
    bucket_mode="day_shift",
    shift_start_hour=7,
    bucket_row_step=2000,
):
  out_df = df_target.copy()
  n_rows = len(out_df)
  if n_rows == 0:
    out_df["_Batch_ID_"] = pd.Series([], dtype=str)
    return out_df

  file_custom_names = file_custom_names or {}

  if mode_choice == "auto_filename":
    if "_Source_File_" in out_df.columns:
      batch_series = out_df["_Source_File_"].map(
          lambda fn: extract_batch_from_filename(fn)[0]
      )
      out_df["_Batch_ID_"] = batch_series.astype(str)
    elif "Source_Batch" in out_df.columns:
      out_df["_Batch_ID_"] = (
          out_df["Source_Batch"]
          .map(lambda s: extract_batch_from_filename(str(s).split(" [")[0])[0])
          .astype(str)
      )
    else:
      out_df["_Batch_ID_"] = default_fallback_label
    return out_df

  if manual_logic_choice == "by_file":
    if "_Source_File_" in out_df.columns:
      out_df["_Batch_ID_"] = out_df["_Source_File_"].map(
          lambda fn: str(file_custom_names.get(fn, fn)).strip() or str(fn)
      )
    elif "Source_Batch" in out_df.columns:
      out_df["_Batch_ID_"] = out_df["Source_Batch"].map(
          lambda sb: str(file_custom_names.get(sb, sb)).strip() or str(sb)
      )
    else:
      out_df["_Batch_ID_"] = str(
          file_custom_names.get(default_fallback_label, default_fallback_label)
      )
    return out_df

  if manual_logic_choice == "by_time_bucket":
    if time_col and time_col != "__ROW_SEQ__" and time_col in out_df.columns:
      out_df["_Batch_ID_"] = _assign_bucket_labels(
          out_df[time_col],
          bucket_mode=bucket_mode,
          shift_start_hour=shift_start_hour,
          fallback_label="未匹配时间",
      )
    else:
      n_bucket = max(1, int(bucket_row_step or 2000))
      seq_arr = (
          out_df["Row_Index"].to_numpy(dtype=int)
          if "Row_Index" in out_df.columns
          else np.arange(1, n_rows + 1)
      )
      b_idx = (seq_arr - 1) // n_bucket
      out_df["_Batch_ID_"] = [
          f"Seg_{i * n_bucket + 1}-{(i + 1) * n_bucket}" for i in b_idx
      ]
    return out_df

  ranges_cfg = time_ranges_cfg or []
  if not ranges_cfg:
    out_df["_Batch_ID_"] = default_fallback_label
    return out_df

  if time_col and time_col != "__ROW_SEQ__" and time_col in out_df.columns:
    dt_s = pd.to_datetime(out_df[time_col], errors="coerce")
    assigned = np.array(["未匹配时间段"] * n_rows, dtype=object)
    for r_item in ranges_cfg:
      b_name = str(r_item.get("name", "")).strip() or "时间批次"
      t_start = pd.to_datetime(r_item.get("start"), errors="coerce")
      t_end = pd.to_datetime(r_item.get("end"), errors="coerce")
      mask = dt_s.notna()
      if pd.notna(t_start):
        mask = mask & (dt_s >= t_start)
      if pd.notna(t_end):
        mask = mask & (dt_s <= t_end)
      assigned[mask.to_numpy(dtype=bool)] = b_name
    out_df["_Batch_ID_"] = assigned
  else:
    seq_arr = (
        out_df["Row_Index"].to_numpy(dtype=int)
        if "Row_Index" in out_df.columns
        else np.arange(1, n_rows + 1)
    )
    assigned = np.array(["未匹配区间"] * n_rows, dtype=object)
    for r_item in ranges_cfg:
      b_name = str(r_item.get("name", "")).strip() or "区间批次"
      s_idx = int(r_item.get("start_row", 1))
      e_idx = int(r_item.get("end_row", n_rows))
      mask = (seq_arr >= s_idx) & (seq_arr <= e_idx)
      assigned[mask] = b_name
    out_df["_Batch_ID_"] = assigned

  return out_df


def _render_batch_identification_controls(
    prefix_key,
    df_sample,
    source_items,
    lang="zh",
    allow_mode=True,
):
  auto_results = [
      (it["display"], extract_batch_from_filename(it["display"]))
      for it in source_items
  ]
  unconfident_files = [disp for disp, (_, _, ok) in auto_results if not ok]

  sec_title = (
      "批次识别与颜色查看 / Batch ID & Color View"
      if lang == "zh"
      else "Batch Identification & Color View"
  )

  with st.sidebar.expander(sec_title, expanded=False):
    if allow_mode:
      mode_options = ["auto_filename", "manual"]
      mode_labels = {
          "auto_filename": (
              "自动按文件名识别（批次+卷号）"
              if lang == "zh"
              else "Auto by Filename (Batch+Roll)"
          ),
          "manual": (
              "手动区分批次（文件 / 时间粒度 / 时间段）"
              if lang == "zh"
              else "Manual Batch Grouping"
          ),
      }
      default_mode_idx = 1 if unconfident_files else 0
      mode_choice = st.selectbox(
          "批次识别方式" if lang == "zh" else "Batch Recognition Mode",
          options=mode_options,
          index=default_mode_idx,
          format_func=lambda x: mode_labels[x],
          key=f"{prefix_key}_batch_mode",
      )
    else:
      mode_choice = "auto_filename"

    if mode_choice == "auto_filename" and auto_results:
      preview_lines = []
      for disp, (b_id, r_tag, ok) in auto_results[:6]:
        r_str = f" · 卷:{r_tag}" if r_tag else ""
        tag_ok = (
            ""
            if ok
            else (" [未明确识别，建议手动]" if lang == "zh" else " [Ambiguous]")
        )
        preview_lines.append(f"`{disp}` → **{b_id}**{r_str}{tag_ok}")
      st.caption(
          "文件名识别预览：\n\n" + "  \n".join(preview_lines)
          if lang == "zh"
          else "Filename preview:\n\n" + "  \n".join(preview_lines)
      )

    manual_logic = "by_file"
    file_custom_names = {}
    time_col = "__ROW_SEQ__"
    time_ranges_cfg = []
    bucket_mode = "day_shift"
    shift_start_hour = 7
    bucket_row_step = 2000

    if mode_choice == "manual":
      manual_logic = st.radio(
          "手动批次划分逻辑" if lang == "zh" else "Manual Grouping Logic",
          options=["by_file", "by_time_bucket", "by_time_range"],
          format_func=lambda x: {
              "by_file": (
                  "按不同文件区分批次" if lang == "zh" else "One Batch per File"
              ),
              "by_time_bucket": (
                  "按时间粒度自动分桶（每小时/每天）"
                  if lang == "zh"
                  else "Fuzzy Time Buckets (Hourly/Daily)"
              ),
              "by_time_range": (
                  "按精确时间范围区分批次"
                  if lang == "zh"
                  else "Exact Time Range"
              ),
          }[x],
          key=f"{prefix_key}_manual_logic",
      )

      if manual_logic == "by_file":
        with st.expander(
            "设定各文件对应批次名称" if lang == "zh" else "Assign Batch per File",
            expanded=False,
        ):
          for idx_s, it in enumerate(source_items):
            c_name = st.text_input(
                f"文件 {idx_s + 1}: {it['display']}",
                value=it["display"],
                key=f"{prefix_key}_file_batch_name_{idx_s}_{it['id']}",
            )
            file_custom_names[it["id"]] = c_name.strip() or it["display"]
            file_custom_names[it["display"]] = c_name.strip() or it["display"]

      elif manual_logic == "by_time_bucket":
        det_col, _ = _detect_datetime_column(df_sample)
        col_candidates = (
            [det_col]
            + [c for c in df_sample.columns if c not in (det_col, "_Batch_ID_")]
            if det_col
            else [c for c in df_sample.columns if c != "_Batch_ID_"]
        )
        col_options = ["__ROW_SEQ__"] + col_candidates
        time_col = st.selectbox(
            "时间列（无时间列则按序号分桶）"
            if lang == "zh"
            else "Time Column (or Row Buckets)",
            options=col_options,
            index=1 if det_col else 0,
            format_func=lambda c: (
                ("行序号分桶 (Row_Index)" if lang == "zh" else "Row Index Buckets")
                if c == "__ROW_SEQ__"
                else str(c)
            ),
            key=f"{prefix_key}_bucket_time_col",
        )
        if time_col != "__ROW_SEQ__":
          bucket_mode = st.selectbox(
              "时间粒度" if lang == "zh" else "Bucket Granularity",
              options=["hour", "2h", "4h", "6h", "12h", "day_shift", "day_cal"],
              index=5,
              format_func=lambda m: {
                  "hour": "每小时 (1H)",
                  "2h": "每 2 小时 (2H)",
                  "4h": "每 4 小时 (4H)",
                  "6h": "每 6 小时 (6H)",
                  "12h": "每 12 小时 (12H)",
                  "day_shift": "每天·班次口径 (默认 07:00)",
                  "day_cal": "每天·自然日 (00:00)",
              }[m],
              key=f"{prefix_key}_bucket_mode",
          )
          if bucket_mode == "day_shift":
            shift_start_hour = int(
                st.number_input(
                    "换班时间点 (0-23)" if lang == "zh" else "Shift Cutoff Hour",
                    min_value=0,
                    max_value=23,
                    value=7,
                    step=1,
                    key=f"{prefix_key}_shift_hour",
                )
            )
        else:
          bucket_row_step = int(
              st.number_input(
                  "每桶行数" if lang == "zh" else "Rows per Bucket",
                  min_value=50,
                  max_value=200000,
                  value=2000,
                  step=500,
                  key=f"{prefix_key}_bucket_row_step",
              )
          )

      else:
        det_col, _ = _detect_datetime_column(df_sample)
        col_candidates = (
            [det_col]
            + [c for c in df_sample.columns if c not in (det_col, "_Batch_ID_")]
            if det_col
            else [c for c in df_sample.columns if c != "_Batch_ID_"]
        )
        col_options = ["__ROW_SEQ__"] + col_candidates
        time_col = st.selectbox(
            "时间列（无时间列则按序号区间）"
            if lang == "zh"
            else "Time Column (or Row Seq)",
            options=col_options,
            index=1 if det_col else 0,
            format_func=lambda c: (
                ("行序号区间 (Row_Index)" if lang == "zh" else "Row Index Range")
                if c == "__ROW_SEQ__"
                else str(c)
            ),
            key=f"{prefix_key}_time_col",
        )

        n_seg = st.number_input(
            "划分时间/区间段数" if lang == "zh" else "Number of Time Ranges",
            min_value=1,
            max_value=20,
            value=min(
                3, max(1, len(source_items) if len(source_items) > 1 else 2)
            ),
            step=1,
            key=f"{prefix_key}_time_seg_cnt",
        )

        with st.expander(
            "配置各时间范围批次" if lang == "zh" else "Configure Time Ranges",
            expanded=False,
        ):
          if time_col != "__ROW_SEQ__" and time_col in df_sample.columns:
            dt_series = pd.to_datetime(
                df_sample[time_col], errors="coerce"
            ).dropna()
            min_t_str = (
                dt_series.min().strftime("%Y-%m-%d %H:%M:%S")
                if not dt_series.empty
                else "2026-01-01 00:00:00"
            )
            max_t_str = (
                dt_series.max().strftime("%Y-%m-%d %H:%M:%S")
                if not dt_series.empty
                else "2026-12-31 23:59:59"
            )
            for seg_i in range(int(n_seg)):
              st.markdown(f"**时段 {seg_i + 1}**")
              b_lbl_in = st.text_input(
                  "批次名称" if lang == "zh" else "Batch Name",
                  value=f"T_Batch_{seg_i + 1}",
                  key=f"{prefix_key}_t_name_{seg_i}",
              )
              tc1, tc2 = st.columns(2)
              t_s_in = tc1.text_input(
                  "开始时间" if lang == "zh" else "Start",
                  value=min_t_str if seg_i == 0 else "",
                  key=f"{prefix_key}_t_start_{seg_i}",
              )
              t_e_in = tc2.text_input(
                  "结束时间" if lang == "zh" else "End",
                  value=max_t_str if seg_i == int(n_seg) - 1 else "",
                  key=f"{prefix_key}_t_end_{seg_i}",
              )
              time_ranges_cfg.append({
                  "name": b_lbl_in,
                  "start": t_s_in.strip() or None,
                  "end": t_e_in.strip() or None,
              })
          else:
            total_r = max(1, len(df_sample))
            step_r = max(1, total_r // int(n_seg))
            for seg_i in range(int(n_seg)):
              st.markdown(f"**区间 {seg_i + 1}**")
              b_lbl_in = st.text_input(
                  "批次名称" if lang == "zh" else "Batch Name",
                  value=f"Range_Batch_{seg_i + 1}",
                  key=f"{prefix_key}_r_name_{seg_i}",
              )
              rc1, rc2 = st.columns(2)
              def_s = seg_i * step_r + 1
              def_e = (
                  total_r
                  if seg_i == int(n_seg) - 1
                  else min(total_r, (seg_i + 1) * step_r)
              )
              s_row = rc1.number_input(
                  "起始行" if lang == "zh" else "Start Row",
                  min_value=1,
                  max_value=max(1, total_r),
                  value=int(def_s),
                  key=f"{prefix_key}_r_start_{seg_i}",
              )
              e_row = rc2.number_input(
                  "结束行" if lang == "zh" else "End Row",
                  min_value=1,
                  max_value=max(1, total_r),
                  value=int(def_e),
                  key=f"{prefix_key}_r_end_{seg_i}",
              )
              time_ranges_cfg.append({
                  "name": b_lbl_in,
                  "start_row": int(s_row),
                  "end_row": int(e_row),
              })

    color_by_batch = st.checkbox(
        "按批次区分颜色查看" if lang == "zh" else "Color-Code by Batch",
        value=False,
        key=f"{prefix_key}_color_by_batch",
    )
    show_batch_markers = st.checkbox(
        "标注批次分界与名称"
        if lang == "zh"
        else "Show Batch Dividers & Labels",
        value=False,
        key=f"{prefix_key}_show_batch_markers",
    )
    show_date_groups = st.checkbox(
        "显示日期/星期分组条"
        if lang == "zh"
        else "Show Date/Weekday Group Bar",
        value=True,
        key=f"{prefix_key}_show_date_groups",
    )
    show_all_boundary_lines = st.checkbox(
        "密集区保留虚线（仅抽稀文字）"
        if lang == "zh"
        else "Keep Dashed Lines When Thinning Labels",
        value=True,
        key=f"{prefix_key}_keep_all_lines",
    )
    shorten_labels = st.checkbox(
        "精简边界名（去前缀/+2h）"
        if lang == "zh"
        else "Shorten Boundary Labels",
        value=True,
        key=f"{prefix_key}_shorten_labels",
    )
    min_px_gap = float(
        st.slider(
            "竖向边界最小间距 (px)" if lang == "zh" else "Min Label Gap (px)",
            min_value=8,
            max_value=48,
            value=16,
            key=f"{prefix_key}_min_px_gap",
        )
    )
    stagger_levels = int(
        st.selectbox(
            "竖向交错层数" if lang == "zh" else "Stagger Levels",
            options=[1, 2, 3],
            index=1,
            key=f"{prefix_key}_stagger_levels",
        )
    )
    legend_position = st.selectbox(
        "图例位置" if lang == "zh" else "Legend Position",
        options=["right", "bottom"],
        index=0,
        key=f"{prefix_key}_legend_pos",
    )

  return {
      "mode_choice": mode_choice,
      "manual_logic": manual_logic,
      "file_custom_names": file_custom_names,
      "time_col": time_col,
      "time_ranges_cfg": time_ranges_cfg,
      "bucket_mode": bucket_mode,
      "shift_start_hour": shift_start_hour,
      "bucket_row_step": bucket_row_step,
      "color_by_batch": bool(color_by_batch),
      "show_batch_markers": bool(show_batch_markers),
      "show_date_groups": bool(show_date_groups),
      "show_all_boundary_lines": bool(show_all_boundary_lines),
      "shorten_labels": bool(shorten_labels),
      "min_px_gap": float(min_px_gap),
      "stagger_levels": int(stagger_levels),
      "legend_position": str(legend_position),
  }


def _overlay_batch_colors_and_labels(
    ax,
    x_seq,
    batch_arr,
    plot_kind="scatter",
    y_vals=None,
    show_markers=True,
    show_all_lines=True,
    shorten_labels=True,
    min_px_gap=16.0,
    stagger_levels=2,
    show_date_groups=True,
):
  if batch_arr is None or len(batch_arr) != len(x_seq) or len(x_seq) == 0:
    return [], [], 0.0

  ordered_batches = []
  for b_val in batch_arr:
    s_b = str(b_val)
    if s_b not in ordered_batches:
      ordered_batches.append(s_b)

  palette_b = _get_batch_palette(len(ordered_batches))
  batch_color_map = {
      b_name: palette_b[i % len(palette_b)]
      for i, b_name in enumerate(ordered_batches)
  }

  segments = []
  cur_b = str(batch_arr[0])
  start_i = 0
  for i in range(1, len(batch_arr)):
    b_cur = str(batch_arr[i])
    if b_cur != cur_b:
      segments.append((cur_b, start_i, i - 1))
      cur_b = b_cur
      start_i = i
  segments.append((cur_b, start_i, len(batch_arr) - 1))

  for _, (b_name, i0, i1) in enumerate(segments):
    col_b = batch_color_map[b_name]
    x_seg = x_seq[i0 : i1 + 1]
    if plot_kind in ("mean", "ts") and y_vals is not None:
      ax.plot(
          x_seg,
          y_vals[i0 : i1 + 1],
          color=col_b,
          lw=1.85 if plot_kind == "ts" else 2.15,
          alpha=0.90,
          zorder=4,
      )
    elif plot_kind == "scatter" and y_vals is not None:
      ax.scatter(
          x_seg,
          y_vals[i0 : i1 + 1],
          color=col_b,
          s=7.5,
          alpha=0.72,
          edgecolors="none",
          zorder=3,
      )

  extra_bottom_axes = 0.0
  if show_markers and len(segments) > 1:
    levels_eff = max(int(stagger_levels), 1)
    trans_bottom = blended_transform_factory(ax.transData, ax.transAxes)
    base_y_axes = -0.055 if plot_kind == "mean" else -0.045
    step_y_axes = 0.078
    max_level_used = 0

    for seg_idx, (b_name, i0, _) in enumerate(segments):
      if seg_idx == 0:
        continue
      prev_b = segments[seg_idx - 1][0]
      d_prev, _ = _extract_date_group_key(prev_b)
      d_cur, _ = _extract_date_group_key(b_name)
      is_date_boundary = bool(d_prev and d_cur and d_prev != d_cur)
      boundary_x = 0.5 * (float(x_seq[i0 - 1]) + float(x_seq[i0]))

      if not is_date_boundary and show_all_lines:
        ax.axvline(
            boundary_x,
            color="#9CA3AF",
            ls="--",
            lw=0.72,
            alpha=0.65,
            zorder=2,
        )

    fig = ax.figure
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    ax_bbox = ax.get_window_extent(renderer=renderer)
    x_min, x_max = ax.get_xlim()
    span = max(x_max - x_min, 1e-9)

    occupied_spans_by_lvl = {lvl: [] for lvl in range(levels_eff)}
    pad_px = max(12.0, float(min_px_gap) * 0.85)

    for seg_idx, (b_name, i0, i1) in enumerate(segments):
      lbl_txt = format_stacked_batch_label(
          b_name,
          shorten=shorten_labels,
          strip_date_prefix=bool(show_date_groups),
      ).strip()
      if not lbl_txt or re.fullmatch(r"[\W_]+", lbl_txt):
        continue
      mid_x = 0.5 * (float(x_seq[i0]) + float(x_seq[i1]))
      px_mid = ax_bbox.x0 + ((mid_x - x_min) / span) * ax_bbox.width

      lines_txt = lbl_txt.splitlines()
      max_line_len = max((len(ln) for ln in lines_txt), default=1)
      est_half_w = max(14.0, max_line_len * 4.4)

      chosen_lvl = None
      for lvl_try in range(levels_eff):
        left_new = px_mid - est_half_w - pad_px
        right_new = px_mid + est_half_w + pad_px
        conflict = any(
            not (right_new < l_old or left_new > r_old)
            for (l_old, r_old) in occupied_spans_by_lvl[lvl_try]
        )
        if not conflict:
          chosen_lvl = lvl_try
          break

      if chosen_lvl is None:
        continue

      occupied_spans_by_lvl[chosen_lvl].append(
          (px_mid - est_half_w - pad_px, px_mid + est_half_w + pad_px)
      )
      max_level_used = max(max_level_used, chosen_lvl)
      lbl_y = base_y_axes - chosen_lvl * step_y_axes

      seg_x0 = float(x_seq[i0])
      seg_x1 = float(x_seq[i1])
      ax.plot(
          [seg_x0, seg_x0],
          [0.0, -0.025],
          transform=trans_bottom,
          color="#6B7280",
          lw=0.8,
          clip_on=False,
          zorder=5,
      )
      ax.plot(
          [seg_x1, seg_x1],
          [0.0, -0.025],
          transform=trans_bottom,
          color="#6B7280",
          lw=0.8,
          clip_on=False,
          zorder=5,
      )

      ax.text(
          mid_x,
          lbl_y,
          lbl_txt,
          transform=trans_bottom,
          rotation=0,
          ha="center",
          va="top",
          fontsize=7.6,
          linespacing=1.1,
          color="#1F2937",
          fontproperties=FONT_PROP,
          clip_on=False,
          zorder=6,
      )

    batch_band_bottom = (
        base_y_axes - (max_level_used + 1) * step_y_axes - 0.03
    )
    extra_bottom_axes = abs(batch_band_bottom)

    if show_date_groups:
      date_groups = []
      for b_name, i0, i1 in segments:
        d_key, d_disp = _extract_date_group_key(b_name)
        if not d_key:
          continue
        if date_groups and date_groups[-1]["key"] == d_key:
          date_groups[-1]["i1"] = i1
        else:
          date_groups.append(
              {"key": d_key, "disp": d_disp, "i0": i0, "i1": i1}
          )

      if date_groups:
        grp_line_y = batch_band_bottom - 0.025
        cap_h = 0.028
        grp_txt_y = grp_line_y - 0.038

        for dg in date_groups:
          gx0 = float(x_seq[dg["i0"]])
          gx1 = float(x_seq[dg["i1"]])
          gmid = 0.5 * (gx0 + gx1)

          ax.plot(
              [gx0, gx1],
              [grp_line_y, grp_line_y],
              transform=trans_bottom,
              color="#374151",
              lw=1.3,
              clip_on=False,
              zorder=6,
          )
          ax.plot(
              [gx0, gx0],
              [grp_line_y - cap_h, grp_line_y + cap_h],
              transform=trans_bottom,
              color="#374151",
              lw=1.3,
              clip_on=False,
              zorder=6,
          )
          ax.plot(
              [gx1, gx1],
              [grp_line_y - cap_h, grp_line_y + cap_h],
              transform=trans_bottom,
              color="#374151",
              lw=1.3,
              clip_on=False,
              zorder=6,
          )
          ax.text(
              gmid,
              grp_txt_y,
              dg["disp"],
              transform=trans_bottom,
              ha="center",
              va="top",
              fontsize=8.2,
              fontweight="bold",
              color="#111827",
              fontproperties=FONT_PROP,
              clip_on=False,
              zorder=6,
          )
        extra_bottom_axes = abs(grp_txt_y) + 0.11

  leg_handles = []
  leg_labels = []
  max_leg = 18
  for b_name in ordered_batches[:max_leg]:
    col_b = batch_color_map[b_name]
    lbl_txt = f"批次: {b_name}"
    if plot_kind in ("mean", "ts"):
      leg_handles.append(
          Line2D([0], [0], marker=None, color=col_b, lw=2.2, label=lbl_txt)
      )
    else:
      leg_handles.append(
          Line2D(
              [0],
              [0],
              marker="o",
              color="none",
              markerfacecolor=col_b,
              markeredgecolor=col_b,
              markersize=6.5,
              label=lbl_txt,
          )
      )
    leg_labels.append(lbl_txt)
  if len(ordered_batches) > max_leg:
    more_txt = f"... (+{len(ordered_batches) - max_leg} 个批次)"
    leg_handles.append(Line2D([0], [0], color="none", label=more_txt))
    leg_labels.append(more_txt)
  return leg_handles, leg_labels, extra_bottom_axes


# ==================== 中英文文案字典 ====================
I18N = {
    "zh": {
        "app_title": "在线检测 SPC 与过程能力分析系统",
        "app_subtitle": (
            "单批堆叠分析与多批次对比分析并行工作台 Developed by xu"
        ),
        "lang_label": "界面语言 / Language",
        "hd_chk": "高清图像模式 (HD 300 DPI，按需开启)",
        "v1_badge": "模式 V1.0",
        "v1_card_title": "单批 / 多同表头批次纵向堆叠分析",
        "v1_card_desc": (
            "适用于同一工位或同表头多批次数据纵向合并后的完整 SPC 能力与趋势分析。"
        ),
        "v1_card_b1": "支持单文件或多同表头文件纵向堆叠合并",
        "v1_card_b2": (
            "涵盖过程能力图、箱线图、时序图、散点图与行均值趋势图"
        ),
        "v1_card_b3": (
            "支持异常点屏蔽、西格玛校准、自定义比例与 Excel / ZIP 导出"
        ),
        "v1_btn": "进入 V1.0 堆叠分析",
        "v2_badge": "模式 V2.0",
        "v2_card_title": "多批次横向对比与分布对齐分析",
        "v2_card_desc": (
            "适用于两个及以上批次之间的 CPK/PPK"
            " 指数对比、分布重叠直方图与均值趋势对比。"
        ),
        "v2_card_b1": "支持多文件/多 Sheet 批次独立清洗与样本对齐",
        "v2_card_b2": "提供 CPK/PPK 对比图、含组直方图与多批次均值趋势图",
        "v2_card_b3": (
            "支持单批次下钻查看能力图与箱线图，并导出多 Sheet 表格"
        ),
        "v2_btn": "进入 V2.0 多批对比",
        "cur_mode_v1": "当前模式：V1.0 堆叠分析",
        "cur_mode_v2": "当前模式：V2.0 多批对比",
        "btn_home": "返回首页",
        "btn_to_v2": "切换 V2.0",
        "btn_to_v1": "切换 V1.0",
        "sec1_v1": "1. 数据上传与项目选择",
        "sec1_v2": "1. 多批次数据上传与项目选择",
        "up_v1": "上传 Excel/CSV 文件（支持多文件纵向堆叠）",
        "up_v2": "上传至少 2 个 Excel/CSV 批次文件",
        "hint_v1": "请在左侧边栏上传 Excel 或 CSV 数据文件以开始分析。",
        "hint_v2_empty": (
            "请在左侧边栏上传至少 2 个数据文件进行多批次对比。"
        ),
        "hint_v2_one": (
            "当前仅上传了 1 个文件，请再上传至少 1 个文件以进行多批次对比。"
        ),
        "pick_proj_prompt_v1": (
            "文件已载入。为避免默认加载全部数据列导致计算量过大，当前**未自动选择任何分析项目**。<br>"
            "请先在左侧 **「选择分析项目组」** 中手动勾选需要分析的项目，核对规格限后点击 **「生成 / 更新所选项目图表」**。"
        ),
        "pick_proj_prompt_v2": (
            "多批次文件已载入。为避免默认计算全部列导致耗时过长，当前**未自动选择任何对比项目**。<br>"
            "请先在左侧 **「选择对比项目组」** 中手动勾选需要对比的项目，核对规格限后点击 **「生成 / 更新所选项目图表」**。"
        ),
        "sheet_sel": "选择工作表 (Sheet)",
        "proj_sel_v1": "选择分析项目组",
        "proj_sel_v2": "选择对比项目组",
        "exp_cols": "微调项目通道列 / 新增项目组",
        "btn_gen": "生成 / 更新所选项目图表",
        "sec2_v1": "2. 规格限设定 (SPEC)",
        "sec2_v2": "2. 对比规格限设定 (SPEC)",
        "spec_tip": (
            "下方已列出所有已选项目 SPEC，全部填好后再点击上方「生成 /"
            " 更新所选项目图表」一次性生效"
        ),
        "reest_btn": "按当前数据重新估算全部已选项目 SPEC",
        "sec3_title": "3. 异常点与数据范围过滤",
        "spike_label": "单点异常值屏蔽",
        "excl_rows": "排除原始行号（如 1-50, 120）",
        "filter_label": "行均值范围过滤",
        "range_align": "多批次样本对齐方式",
        "border_chk": "导出/显示图表外边框",
        "zip_btn_v1": "打包生成全部项目图表 ZIP",
        "zip_btn_v2": "打包生成多批次对比图表 ZIP",
        "zip_dl": "下载图表压缩包 (.zip)",
        "dl_btn": "导出筛选后数据 (.xlsx)",
        "dl_png": "下载 PNG 图片",
        "load_data_chk": (
            "加载明细数据表并生成 Excel 导出文件（数据量大时按需勾选，避免调图卡顿）"
        ),
        "tab_cap": "过程能力图",
        "tab_box": "箱线图",
        "tab_ts": "时序图",
        "tab_sc": "散点图",
        "tab_mean": "行均值趋势图",
        "tab_data": "明细数据与导出",
        "v2_tab_cmp": "多批次对比视图",
        "v2_tab_single": "单批次明细视图",
        "v2_tab_data": "各批次数据与导出",
    },
    "en": {
        "app_title": "Online Inspection SPC & Process Capability System",
        "app_subtitle": (
            "Parallel Workbench for Single/Stacked Analysis and Multi-Batch"
            " Comparison - Developed by xu"
        ),
        "lang_label": "Language / 界面语言",
        "hd_chk": "HD Image Mode (300 DPI, on demand)",
        "v1_badge": "MODE V1.0",
        "v1_card_title": "Single / Stacked Same-Header Analysis",
        "v1_card_desc": (
            "Designed for single files or vertically stacked batches sharing the"
            " same structure for full SPC & trend analysis."
        ),
        "v1_card_b1": "Vertical stacking for single or multiple same-schema files",
        "v1_card_b2": (
            "Capability report, box plot, time series, scatter plot & row mean"
            " trend"
        ),
        "v1_card_b3": (
            "Spike masking, sigma tuning, custom aspect ratios & Excel/ZIP"
            " export"
        ),
        "v1_btn": "Open V1.0 Stacked Mode",
        "v2_badge": "MODE V2.0",
        "v2_card_title": "Multi-Batch Comparison & Alignment",
        "v2_card_desc": (
            "Designed for comparing CPK/PPK capability, distribution"
            " histograms, and mean trends across two or more batches."
        ),
        "v2_card_b1": (
            "Independent cleaning and sample range alignment across batches"
        ),
        "v2_card_b2": (
            "CPK/PPK comparison chart, grouped histogram & multi-batch mean"
            " trend"
        ),
        "v2_card_b3": (
            "Drill down into single-batch capability & box plots with"
            " multi-sheet export"
        ),
        "v2_btn": "Open V2.0 Comparison Mode",
        "cur_mode_v1": "Active Mode: V1.0 Stacked",
        "cur_mode_v2": "Active Mode: V2.0 Comparison",
        "btn_home": "Home",
        "btn_to_v2": "Switch V2.0",
        "btn_to_v1": "Switch V1.0",
        "sec1_v1": "1. Data Upload & Group Selection",
        "sec1_v2": "1. Multi-Batch Upload & Group Selection",
        "up_v1": "Upload Excel/CSV files (supports vertical stacking)",
        "up_v2": "Upload at least 2 Excel/CSV batch files",
        "hint_v1": "Upload Excel or CSV files in the sidebar to begin.",
        "hint_v2_empty": (
            "Upload at least 2 batch files in the sidebar for comparison."
        ),
        "hint_v2_one": (
            "Only 1 file uploaded. Upload at least 1 more file to compare"
            " batches."
        ),
        "pick_proj_prompt_v1": (
            "File loaded. To prevent heavy computation from loading all numeric"
            " columns by default, **no groups are selected yet**.<br>"
            "Please manually select target groups under **Select Analysis"
            " Groups** on the left, review SPECs, and click **Generate / Update"
            " Charts**."
        ),
        "pick_proj_prompt_v2": (
            "Batch files loaded. To avoid heavy computation across all columns"
            " by default, **no comparison groups are selected yet**.<br>"
            "Please manually select target groups under **Select Comparison"
            " Groups** on the left, review SPECs, and click **Generate / Update"
            " Charts**."
        ),
        "sheet_sel": "Select Sheet",
        "proj_sel_v1": "Select Analysis Groups",
        "proj_sel_v2": "Select Comparison Groups",
        "exp_cols": "Adjust Channels / Add Group",
        "btn_gen": "Generate / Update Charts",
        "sec2_v1": "2. Specification Limits (SPEC)",
        "sec2_v2": "2. Comparison SPEC Limits",
        "spec_tip": (
            "All selected groups are listed below. Edit all SPECs first, then"
            " click 'Generate / Update Charts' once."
        ),
        "reest_btn": "Re-estimate All Selected SPECs",
        "sec3_title": "3. Outlier & Range Filtering",
        "spike_label": "Single-Point Spike Masking",
        "excl_rows": "Exclude Row Indices (e.g. 1-50, 120)",
        "filter_label": "Row Mean Range Filter",
        "range_align": "Multi-Batch Sample Alignment",
        "border_chk": "Show chart border",
        "zip_btn_v1": "Build All-Groups Chart ZIP",
        "zip_btn_v2": "Build Multi-Batch Chart ZIP",
        "zip_dl": "Download Charts (.zip)",
        "dl_btn": "Export Filtered Data (.xlsx)",
        "dl_png": "Download PNG",
        "load_data_chk": (
            "Load detail tables & generate Excel export (check on demand for"
            " large datasets)"
        ),
        "tab_cap": "Capability",
        "tab_box": "Box Plot",
        "tab_ts": "Time Series",
        "tab_sc": "Scatter Plot",
        "tab_mean": "Row Mean Trend",
        "tab_data": "Data & Export",
        "v2_tab_cmp": "Batch Comparison",
        "v2_tab_single": "Single Batch Detail",
        "v2_tab_data": "Batch Data & Export",
    },
}


def t(key):
  lang = st.session_state.get("ui_lang", "zh")
  return I18N.get(lang, I18N["zh"]).get(key, key)


def get_active_dpi():
  return DPI_HD if st.session_state.get("hd_mode", False) else DPI_STD


def _build_v1_titles_from_base(base_name, lang="zh"):
  clean_base = str(base_name or "").strip()
  return (
      f"{clean_base} Process Capability Report",
      f"{clean_base} Box Plot",
      f"{clean_base} Time Series Plot",
      f"{clean_base} Scatter Series Plot",
      f"{clean_base} 均值趋势" if lang == "zh" else f"{clean_base} Row Mean Trend",
  )


def _build_v2_titles_from_base(base_name, lang="zh"):
  clean_base = str(base_name or "").strip()
  return (
      f"{clean_base} Multi-Batch CPK Comparison",
      f"{clean_base} Grouped Histogram",
      f"{clean_base} 均值趋势对比" if lang == "zh" else f"{clean_base} Mean Trend Comparison",
      f"{clean_base} Process Capability Report",
      f"{clean_base} Box Plot",
  )


def render_selection_callout(body_html, available_groups=None, lang="zh"):
  badge_txt = (
      "请先手动选择分析项目" if lang == "zh" else "Select Target Groups First"
  )
  avail_line = ""
  if available_groups:
    preview = "、".join(str(g) for g in available_groups[:12])
    if len(available_groups) > 12:
      preview += f" ...（共 {len(available_groups)} 项）"
    lbl_avail = "已识别可选项目：" if lang == "zh" else "Detected groups: "
    avail_line = (
        f"<div style='margin-top:8px;font-size:12.5px;opacity:0.85;'>"
        f"<strong>{lbl_avail}</strong>{preview}</div>"
    )
  st.markdown(
      f"""
      <div style="
          border-left: 5px solid #D97706;
          border-top: 1px solid rgba(217, 119, 6, 0.28);
          border-right: 1px solid rgba(217, 119, 6, 0.28);
          border-bottom: 1px solid rgba(217, 119, 6, 0.28);
          background: rgba(245, 158, 11, 0.08);
          padding: 14px 18px;
          border-radius: 0 10px 10px 0;
          margin: 10px 0 16px 0;
          line-height: 1.65;
          font-size: 14px;
      ">
        <div style="font-weight: 700; font-size: 14.5px; margin-bottom: 4px;">{badge_txt}</div>
        <div>{body_html}</div>
        {avail_line}
      </div>
      """,
      unsafe_allow_html=True,
  )


# ==================== 文件读取与字段推断辅助函数 ====================
@st.cache_data(show_spinner=False)
def load_workbook_sheets(file_bytes, file_name):
  ext = os.path.splitext(file_name)[1].lower()
  bio = io.BytesIO(file_bytes)
  if ext == ".csv":
    for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030", "latin1"):
      try:
        bio.seek(0)
        df = pd.read_csv(bio, encoding=enc)
        return {"Sheet1": df}
      except Exception:
        continue
    bio.seek(0)
    return {"Sheet1": pd.read_csv(bio)}
  elif ext == ".xls":
    excel_file = pd.ExcelFile(bio, engine="xlrd")
  else:
    excel_file = pd.ExcelFile(bio, engine="openpyxl")

  sheets = {}
  for sh_name in excel_file.sheet_names:
    sheets[sh_name] = excel_file.parse(sh_name)
  return sheets


def detect_spec_from_columns(df, cols):
  lsl_val, target_val, usl_val = None, None, None
  spec_cols = set()
  for c in cols:
    name = str(c).strip().lower()
    series_num = pd.to_numeric(df[c], errors="coerce").dropna()
    if series_num.empty:
      continue
    val = float(series_num.iloc[0])
    if name in ("lsl", "lower_spec", "spec_low", "规格下限"):
      lsl_val = val
      spec_cols.add(c)
    elif name in ("usl", "upper_spec", "spec_high", "规格上限"):
      usl_val = val
      spec_cols.add(c)
    elif name in ("target", "nominal", "中心值", "目标值"):
      target_val = val
      spec_cols.add(c)
  return {
      "lsl": lsl_val,
      "target": target_val,
      "usl": usl_val,
      "spec_cols": spec_cols,
  }


_DIRECTION_TOKENS = (
    r"(?:DS|OS|L|R|LEFT|RIGHT|MID|CENTER|CENTRE|TOP|BOT|BOTTOM|IN|OUT|DRIVE|OPER|OP)"
)
_DIR_SUFFIX_RE = re.compile(
    rf"(?:[\s_\-]*[\(\[（【]\s*{_DIRECTION_TOKENS}\s*[\)\]）】]|(?:[\s_\-]+){_DIRECTION_TOKENS})$",
    flags=re.IGNORECASE,
)
_SEQ_SUFFIX_RE = re.compile(r"[\s_\-#]*\d+$")


def _normalize_parameter_name(col_name):
  s = str(col_name).strip()
  if not s:
    return s
  prev = None
  cur = s
  while cur != prev:
    prev = cur
    cur = _DIR_SUFFIX_RE.sub("", cur).strip()
    cur = _SEQ_SUFFIX_RE.sub("", cur).strip()
  return cur if cur else s


def infer_parameter_groups(cols):
  groups = {}
  order = []
  for c in cols:
    prefix = _normalize_parameter_name(c)
    if prefix not in groups:
      groups[prefix] = []
      order.append(prefix)
    groups[prefix].append(c)
  return order, groups


def render_chart_action_bar(png_bytes, file_name, key_prefix):
  st.download_button(
      label=t("dl_png"),
      data=png_bytes,
      file_name=file_name,
      mime="image/png",
      key=f"{key_prefix}_dl_png",
  )


@st.cache_data(show_spinner=False)
def parse_exclude_indices(range_text, max_row):
  excluded = set()
  if not range_text or not str(range_text).strip():
    return excluded
  parts = re.split(r"[,，;；\s]+", str(range_text).strip())
  for part in parts:
    if not part:
      continue
    if "-" in part:
      bounds = part.split("-", 1)
      try:
        start_r = max(1, int(bounds[0]))
        end_r = min(max_row, int(bounds[1]))
        if start_r <= end_r:
          excluded.update(range(start_r, end_r + 1))
      except ValueError:
        pass
    else:
      try:
        r = int(part)
        if 1 <= r <= max_row:
          excluded.add(r)
      except ValueError:
        pass
  return excluded


def compute_within_std(mat, flat_vals):
  s_ov = float(np.std(flat_vals, ddof=1)) if len(flat_vals) >= 2 else 0.0
  if mat.shape[1] >= 2:
    r_counts = np.sum(~np.isnan(mat), axis=1)
    v_rows = r_counts >= 2
    if np.any(v_rows):
      s_val = mat[v_rows]
      r_means = np.nanmean(s_val, axis=1, keepdims=True)
      ss_w = np.nansum((s_val - r_means) ** 2)
      df_w = int(np.sum(r_counts[v_rows] - 1))
      if df_w > 0:
        return float(np.sqrt(ss_w / df_w))
    return s_ov
  if len(flat_vals) >= 2:
    mr_arr = np.abs(np.diff(flat_vals))
    m_mr = float(np.mean(mr_arr)) if len(mr_arr) > 0 else 0.0
    if m_mr > 0:
      return m_mr / 1.12838
  return s_ov


def _compute_spc_metrics_from_clean(
    df_c,
    df_r,
    cell_cnt,
    valid_cols,
    p_lsl,
    p_target,
    p_usl,
    apply_tuning,
    center_align_pct,
    tuning_mode,
    manual_target_sigma,
    target_cpk_goal,
    extra_meta=None,
):
  df_c = df_c.copy()
  df_r = df_r.copy()
  s_mat_raw = df_c[valid_cols].to_numpy(dtype=float)
  v_vals_raw = s_mat_raw[~np.isnan(s_mat_raw)]
  if len(v_vals_raw) < 2:
    return None

  orig_m = float(np.mean(v_vals_raw))
  orig_wi = compute_within_std(s_mat_raw, v_vals_raw)

  if apply_tuning and orig_wi > 0:
    adj_mean = orig_m + (p_target - orig_m) * (center_align_pct / 100.0)
    if (
        tuning_mode == "直接指定目标西格玛 (σ)"
        and manual_target_sigma is not None
    ):
      tgt_wi = float(manual_target_sigma)
    else:
      min_dist = min(p_usl - adj_mean, adj_mean - p_lsl)
      tgt_wi = min_dist / (3.0 * target_cpk_goal) if min_dist > 0 else orig_wi
    ratio = tgt_wi / orig_wi
    for c_name in valid_cols:
      df_c[c_name] = adj_mean + (df_c[c_name] - orig_m) * ratio
    df_c["_Row_Mean_"] = df_c[valid_cols].mean(axis=1)
  elif "_Row_Mean_" not in df_c.columns:
    df_c["_Row_Mean_"] = df_c[valid_cols].mean(axis=1)

  s_mat = df_c[valid_cols].to_numpy(dtype=float)
  v_vals = s_mat[~np.isnan(s_mat)]
  if len(v_vals) < 2:
    return None

  s_mean = float(np.mean(v_vals))
  s_ov = float(np.std(v_vals, ddof=1))
  s_wi = compute_within_std(s_mat, v_vals)
  tot_n = int(len(v_vals))

  cp_v = (p_usl - p_lsl) / (6.0 * s_wi) if s_wi > 0 else np.nan
  cpl_v = (s_mean - p_lsl) / (3.0 * s_wi) if s_wi > 0 else np.nan
  cpu_v = (p_usl - s_mean) / (3.0 * s_wi) if s_wi > 0 else np.nan
  cpk_v = (
      min(cpl_v, cpu_v)
      if (np.isfinite(cpl_v) and np.isfinite(cpu_v))
      else np.nan
  )

  pp_v = (p_usl - p_lsl) / (6.0 * s_ov) if s_ov > 0 else np.nan
  ppl_v = (s_mean - p_lsl) / (3.0 * s_ov) if s_ov > 0 else np.nan
  ppu_v = (p_usl - s_mean) / (3.0 * s_ov) if s_ov > 0 else np.nan
  ppk_v = (
      min(ppl_v, ppu_v)
      if (np.isfinite(ppl_v) and np.isfinite(ppu_v))
      else np.nan
  )

  obs_lt = float(np.sum(v_vals < p_lsl)) / tot_n * 1e6
  obs_gt = float(np.sum(v_vals > p_usl)) / tot_n * 1e6
  obs_tot = obs_lt + obs_gt

  exp_ov_lt = (
      float(stats.norm.cdf((p_lsl - s_mean) / s_ov) * 1e6) if s_ov > 0 else 0.0
  )
  exp_ov_gt = (
      float((1.0 - stats.norm.cdf((p_usl - s_mean) / s_ov)) * 1e6)
      if s_ov > 0
      else 0.0
  )
  exp_ov_tot = exp_ov_lt + exp_ov_gt

  exp_wi_lt = (
      float(stats.norm.cdf((p_lsl - s_mean) / s_wi) * 1e6) if s_wi > 0 else 0.0
  )
  exp_wi_gt = (
      float((1.0 - stats.norm.cdf((p_usl - s_mean) / s_wi)) * 1e6)
      if s_wi > 0
      else 0.0
  )
  exp_wi_tot = exp_wi_lt + exp_wi_gt

  out = {
      "cols": list(valid_cols),
      "lsl": float(p_lsl),
      "target": float(p_target),
      "usl": float(p_usl),
      "df_clean": df_c,
      "df_removed": df_r,
      "masked_cells": int(cell_cnt),
      "all_valid_vals": v_vals,
      "total_n": tot_n,
      "sample_mean": s_mean,
      "std_overall": s_ov,
      "std_within": s_wi,
      "cp": cp_v,
      "cpl": cpl_v,
      "cpu": cpu_v,
      "cpk": cpk_v,
      "pp": pp_v,
      "ppl": ppl_v,
      "ppu": ppu_v,
      "ppk": ppk_v,
      "obs_lt_lsl": obs_lt,
      "obs_gt_usl": obs_gt,
      "obs_total": obs_tot,
      "exp_ov_lt_lsl": exp_ov_lt,
      "exp_ov_gt_usl": exp_ov_gt,
      "exp_ov_total": exp_ov_tot,
      "exp_wi_lt_lsl": exp_wi_lt,
      "exp_wi_gt_usl": exp_wi_gt,
      "exp_wi_total": exp_wi_tot,
  }
  if extra_meta:
    out.update(extra_meta)
  return out


def _apply_spike_and_row_filter(
    df_src,
    valid_cols,
    p_lsl,
    p_target,
    p_usl,
    spike_mode,
    spike_param_val,
    spike_action,
    pt_min_val,
    pt_max_val,
    exclude_ranges_str,
    filter_mode,
    custom_min,
    custom_max,
):
  excl_set = parse_exclude_indices(exclude_ranges_str, len(df_src))
  df_w = df_src.copy()
  sub_raw = df_w[valid_cols].to_numpy(dtype=float)
  sp_mask = np.zeros_like(sub_raw, dtype=bool)

  if spike_mode != "不启用单点屏蔽":
    if spike_mode == "智能抗差识别（偏离中位数 N 倍 MAD）":
      v_flat = sub_raw[~np.isnan(sub_raw)]
      if len(v_flat) > 0:
        med_v = float(np.median(v_flat))
        mad_v = float(np.median(np.abs(v_flat - med_v)))
        r_sig = mad_v * 1.4826
        if r_sig <= 1e-12:
          q75, q25 = np.percentile(v_flat, [75, 25])
          r_sig = max((q75 - q25) / 1.349, (p_usl - p_lsl) / 6.0, 1e-6)
        low_b = med_v - spike_param_val * r_sig
        high_b = med_v + spike_param_val * r_sig
        sp_mask = (~np.isnan(sub_raw)) & (
            (sub_raw < low_b) | (sub_raw > high_b)
        )
    elif spike_mode == "按各项目 SPEC 公差倍数识别":
      sp_span = p_usl - p_lsl
      low_b = p_target - spike_param_val * sp_span
      high_b = p_target + spike_param_val * sp_span
      sp_mask = (~np.isnan(sub_raw)) & (
          (sub_raw < low_b) | (sub_raw > high_b)
      )
    elif (
        spike_mode == "自定义单点有效数值区间"
        and pt_min_val is not None
        and pt_max_val is not None
    ):
      sp_mask = (~np.isnan(sub_raw)) & (
          (sub_raw < pt_min_val) | (sub_raw > pt_max_val)
      )

  cell_cnt = int(np.sum(sp_mask))
  row_has_sp = np.any(sp_mask, axis=1)

  if cell_cnt > 0 and spike_action == "置空该单元格（保留行内其他列）":
    cleaned = sub_raw.copy()
    cleaned[sp_mask] = np.nan
    for idx_c, c_name in enumerate(valid_cols):
      df_w[c_name] = cleaned[:, idx_c]

  df_w["_Row_Mean_"] = df_w[valid_cols].mean(axis=1)

  m_not_nan = df_w["_Row_Mean_"].notna()
  m_not_rng = ~df_w["Row_Index"].isin(excl_set)
  m_no_sp_row = (
      pd.Series(~row_has_sp, index=df_w.index)
      if (cell_cnt > 0 and spike_action == "剔除包含异常点的整行")
      else pd.Series(True, index=df_w.index)
  )
  m_val_ok = pd.Series(True, index=df_w.index)

  if filter_mode == "按各项目 SPEC 范围过滤":
    m_val_ok = (df_w["_Row_Mean_"] >= p_lsl) & (df_w["_Row_Mean_"] <= p_usl)
  elif (
      filter_mode == "按自定义范围过滤（超出设定区间屏蔽）"
      and custom_min is not None
      and custom_max is not None
  ):
    m_val_ok = (df_w["_Row_Mean_"] >= custom_min) & (
        df_w["_Row_Mean_"] <= custom_max
    )

  v_mask = m_not_nan & m_not_rng & m_no_sp_row & m_val_ok
  df_c = df_w[v_mask].copy().reset_index(drop=True)
  df_r = df_src[~v_mask].copy().reset_index(drop=True)
  return df_c, df_r, cell_cnt


@st.cache_data(show_spinner=False)
def cached_build_v1_bundle(
    df_raw,
    proj_cols,
    p_lsl,
    p_target,
    p_usl,
    spike_mode,
    spike_param_val,
    spike_action,
    pt_min_val,
    pt_max_val,
    exclude_ranges_str,
    filter_mode,
    custom_min,
    custom_max,
    apply_tuning,
    center_align_pct,
    tuning_mode,
    manual_target_sigma,
    target_cpk_goal,
):
  valid_cols = [c for c in proj_cols if c in df_raw.columns]
  if not valid_cols:
    return None
  df_c, df_r, cell_cnt = _apply_spike_and_row_filter(
      df_raw,
      valid_cols,
      p_lsl,
      p_target,
      p_usl,
      spike_mode,
      spike_param_val,
      spike_action,
      pt_min_val,
      pt_max_val,
      exclude_ranges_str,
      filter_mode,
      custom_min,
      custom_max,
  )
  return _compute_spc_metrics_from_clean(
      df_c,
      df_r,
      cell_cnt,
      valid_cols,
      p_lsl,
      p_target,
      p_usl,
      apply_tuning,
      center_align_pct,
      tuning_mode,
      manual_target_sigma,
      target_cpk_goal,
  )


@st.cache_data(show_spinner=False)
def cached_prefilter_v2_batch(
    df_src,
    batch_label,
    proj_cols,
    p_lsl,
    p_target,
    p_usl,
    spike_mode,
    spike_param_val,
    spike_action,
    pt_min_val,
    pt_max_val,
    exclude_ranges_str,
    filter_mode,
    custom_min,
    custom_max,
):
  valid_cols = [c for c in proj_cols if c in df_src.columns]
  if not valid_cols:
    return None
  df_c, df_r, cell_cnt = _apply_spike_and_row_filter(
      df_src,
      valid_cols,
      p_lsl,
      p_target,
      p_usl,
      spike_mode,
      spike_param_val,
      spike_action,
      pt_min_val,
      pt_max_val,
      exclude_ranges_str,
      filter_mode,
      custom_min,
      custom_max,
  )
  if len(df_c) < 2:
    return None
  return {
      "batch_label": batch_label,
      "valid_cols": valid_cols,
      "df_clean": df_c,
      "df_removed": df_r,
      "masked_cells": cell_cnt,
  }


def save_fig_with_border(fig, show_outer_border=True, use_tight=False):
  fig.patch.set_facecolor("white")
  dpi_val = int(round(float(fig.get_dpi() or DPI_STD)))
  buf = io.BytesIO()
  try:
    if use_tight:
      if show_outer_border:
        fig.canvas.draw()
        renderer = getattr(fig.canvas, "get_renderer", lambda: None)()
        fig_w_in, fig_h_in = fig.get_size_inches()
        pad_in = 0.16
        if renderer is not None:
          bbox_in = fig.get_tightbbox(renderer)
          if (
              bbox_in is not None
              and bbox_in.width > 0
              and bbox_in.height > 0
              and fig_w_in > 0
              and fig_h_in > 0
          ):
            x0 = (bbox_in.x0 - pad_in) / fig_w_in
            y0 = (bbox_in.y0 - pad_in) / fig_h_in
            w_norm = (bbox_in.width + 2 * pad_in) / fig_w_in
            h_norm = (bbox_in.height + 2 * pad_in) / fig_h_in
            border_rect = Rectangle(
                (x0, y0),
                w_norm,
                h_norm,
                transform=fig.transFigure,
                fill=False,
                edgecolor="#D9D9D9",
                linewidth=0.9,
                zorder=100,
                clip_on=False,
            )
            fig.patches.append(border_rect)
        fig.savefig(
            buf,
            format="png",
            dpi=dpi_val,
            bbox_inches="tight",
            pad_inches=pad_in,
        )
      else:
        fig.savefig(
            buf,
            format="png",
            dpi=dpi_val,
            bbox_inches="tight",
            pad_inches=0.16,
        )
    else:
      if show_outer_border:
        fig.patch.set_edgecolor("#D9D9D9")
        fig.patch.set_linewidth(1.6)
      fig.savefig(
          buf,
          format="png",
          dpi=dpi_val,
          facecolor=fig.get_facecolor(),
          edgecolor=fig.get_edgecolor(),
      )
  except Exception:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=dpi_val)
  plt.close(fig)
  return buf.getvalue()


def _bundle_fingerprint(b):
  h = hashlib.md5()
  h.update(
      f"{b['total_n']}|{b['sample_mean']:.6f}|{b['std_overall']:.6f}|{b['std_within']:.6f}|"
      f"{b['lsl']:.6f}|{b['target']:.6f}|{b['usl']:.6f}|{','.join(map(str, b['cols']))}".encode(
          "utf-8"
      )
  )
  if len(b["all_valid_vals"]) > 0:
    arr = b["all_valid_vals"]
    h.update(
        f"{float(arr[0]):.6f}|{float(arr[-1]):.6f}|{float(np.sum(arr[: min(200, len(arr))])):.6f}".encode(
            "utf-8"
        )
    )
  return h.hexdigest()


# ==================== 首页版本模式入口 ====================
if "app_mode" not in st.session_state:
  st.session_state["app_mode"] = "home"
if "ui_lang" not in st.session_state:
  st.session_state["ui_lang"] = "zh"
if "hd_mode" not in st.session_state:
  st.session_state["hd_mode"] = False


def _inject_global_ui_polish():
  st.markdown(
      """
        <style>
        .block-container {
            padding-top: 1.35rem;
            padding-bottom: 2.0rem;
        }
        .mode-card-equal {
            border: 1px solid rgba(148, 163, 184, 0.28);
            border-radius: 14px;
            padding: 24px 26px;
            background: rgba(148, 163, 184, 0.035);
            height: 295px;
            display: flex;
            flex-direction: column;
            justify-content: space-between;
            box-sizing: border-box;
            transition: border-color 0.18s ease, background-color 0.18s ease;
        }
        .mode-card-equal:hover {
            border-color: rgba(100, 116, 139, 0.55);
            background: rgba(148, 163, 184, 0.06);
        }
        .mode-card-badge {
            display: inline-block;
            background: rgba(100, 116, 139, 0.14);
            color: inherit;
            border: 1px solid rgba(148, 163, 184, 0.35);
            font-size: 11.5px;
            font-weight: 600;
            letter-spacing: 0.03em;
            padding: 3px 11px;
            border-radius: 999px;
            width: fit-content;
        }
        .mode-card-title {
            margin: 14px 0 10px 0;
            font-size: 19.5px;
            font-weight: 700;
            line-height: 1.35;
        }
        .mode-card-desc {
            font-size: 13.8px;
            line-height: 1.65;
            opacity: 0.88;
            margin-bottom: 10px;
        }
        .mode-card-list {
            font-size: 13.2px;
            line-height: 1.75;
            padding-left: 18px;
            margin: 0;
            opacity: 0.9;
        }
        .v2-section-bar {
            display: flex;
            align-items: center;
            justify-content: space-between;
            padding: 6px 0 8px 0;
            margin-bottom: 10px;
            border-bottom: 1px solid rgba(148, 163, 184, 0.25);
        }
        .v2-section-title {
            font-size: 14px;
            font-weight: 700;
        }
        .v2-section-meta {
            font-size: 12.5px;
            opacity: 0.85;
        }
        </style>
        """,
      unsafe_allow_html=True,
  )


def render_language_selector(key_suffix, in_sidebar=False):
  options = ["zh", "en"]
  labels = {"zh": "中文", "en": "English"}
  cur_idx = 0 if st.session_state.get("ui_lang", "zh") == "zh" else 1
  target = st.sidebar if in_sidebar else st
  chosen = target.selectbox(
      t("lang_label"),
      options=options,
      index=cur_idx,
      format_func=lambda x: labels[x],
      key=f"lang_sel_{key_suffix}",
  )
  if chosen != st.session_state.get("ui_lang"):
    st.session_state["ui_lang"] = chosen
    st.rerun()


def render_landing_page():
  _inject_global_ui_polish()
  top_l, top_r = st.columns([5.2, 1.0])
  with top_l:
    st.title(t("app_title"))
    st.caption(t("app_subtitle"))
  with top_r:
    st.markdown("<div style='height:12px;'></div>", unsafe_allow_html=True)
    render_language_selector("landing", in_sidebar=False)

  st.markdown("---")
  col_v1, col_v2 = st.columns(2, gap="large")

  with col_v1:
    st.markdown(
        f"""
            <div class="mode-card-equal">
              <div>
                <div class="mode-card-badge">{t("v1_badge")}</div>
                <div class="mode-card-title">{t("v1_card_title")}</div>
                <div class="mode-card-desc">{t("v1_card_desc")}</div>
                <ul class="mode-card-list">
                  <li>{t("v1_card_b1")}</li>
                  <li>{t("v1_card_b2")}</li>
                  <li>{t("v1_card_b3")}</li>
                </ul>
              </div>
            </div>
            """,
        unsafe_allow_html=True,
    )
    st.markdown("<div style='height:12px;'></div>", unsafe_allow_html=True)
    if st.button(
        t("v1_btn"), key="enter_v1_btn", use_container_width=True
    ):
      st.session_state["app_mode"] = "v1"
      st.rerun()

  with col_v2:
    st.markdown(
        f"""
            <div class="mode-card-equal">
              <div>
                <div class="mode-card-badge">{t("v2_badge")}</div>
                <div class="mode-card-title">{t("v2_card_title")}</div>
                <div class="mode-card-desc">{t("v2_card_desc")}</div>
                <ul class="mode-card-list">
                  <li>{t("v2_card_b1")}</li>
                  <li>{t("v2_card_b2")}</li>
                  <li>{t("v2_card_b3")}</li>
                </ul>
              </div>
            </div>
            """,
        unsafe_allow_html=True,
    )
    st.markdown("<div style='height:12px;'></div>", unsafe_allow_html=True)
    if st.button(
        t("v2_btn"), key="enter_v2_btn", use_container_width=True
    ):
      st.session_state["app_mode"] = "v2"
      st.rerun()


def render_sidebar_mode_switcher(current_mode):
  _inject_global_ui_polish()
  with st.sidebar:
    render_language_selector(f"sb_{current_mode}", in_sidebar=False)
    hd_val = st.checkbox(
        t("hd_chk"),
        value=bool(st.session_state.get("hd_mode", False)),
        key=f"hd_mode_chk_{current_mode}",
    )
    if hd_val != st.session_state.get("hd_mode", False):
      st.session_state["hd_mode"] = hd_val
      st.rerun()
    badge_txt = (
        t("cur_mode_v1") if current_mode == "v1" else t("cur_mode_v2")
    )
    st.markdown(
        f"<div style='border:1px solid rgba(148,163,184,0.35);"
        f"background:rgba(148,163,184,0.1);font-size:12px;font-weight:600;"
        f"padding:6px 10px;border-radius:7px;text-align:center;margin-bottom:8px;'>"
        f"{badge_txt}</div>",
        unsafe_allow_html=True,
    )
    nav1, nav2 = st.columns(2)
    if nav1.button(
        t("btn_home"), key=f"go_home_{current_mode}", use_container_width=True
    ):
      st.session_state["app_mode"] = "home"
      st.rerun()
    target_m = "v2" if current_mode == "v1" else "v1"
    target_lbl = t("btn_to_v2") if current_mode == "v1" else t("btn_to_v1")
    if nav2.button(
        target_lbl, key=f"switch_to_{target_m}", use_container_width=True
    ):
      st.session_state["app_mode"] = target_m
      st.rerun()
    st.markdown("---")


def _style_closed_axes(ax, grid_y=True, grid_x=False):
  ax.set_facecolor("white")
  for side in ("top", "right", "left", "bottom"):
    ax.spines[side].set_visible(True)
    ax.spines[side].set_color("#9CA3AF")
    ax.spines[side].set_linewidth(0.95)
  if grid_y:
    ax.yaxis.grid(True, linestyle="-", linewidth=0.65, color="#E5E7EB")
  if grid_x:
    ax.xaxis.grid(True, linestyle="-", linewidth=0.65, color="#E5E7EB")
  ax.set_axisbelow(True)


# ==================== 缓存版绘图函数 ====================
@st.cache_data(show_spinner=False)
def cached_capability_png(
    data_fp,
    b,
    title_str,
    w_in,
    h_in,
    show_outer_border,
    x_mode_opt="Auto",
    xmin_val=None,
    xmax_val=None,
    dpi_val=DPI_STD,
):
  fig = plt.figure(figsize=(w_in, h_in), dpi=int(dpi_val))
  scale_f = min(w_in / 9.6, h_in / 7.2)
  font_panel = max(8.4, 9.5 * scale_f)
  font_title = max(13.0, 15.0 * scale_f)

  gs = fig.add_gridspec(
      2,
      3,
      width_ratios=[1.12, 2.25, 1.02],
      height_ratios=[3.55, 1.2],
      wspace=0.08,
      hspace=0.22,
  )
  ax_left = fig.add_subplot(gs[0, 0])
  ax_mid = fig.add_subplot(gs[0, 1])
  ax_right = fig.add_subplot(gs[0, 2])
  ax_bot_left = fig.add_subplot(gs[1, 0])
  ax_bot_mid = fig.add_subplot(gs[1, 1])
  ax_bot_right = fig.add_subplot(gs[1, 2])
  for ax_tmp in (ax_left, ax_right, ax_bot_left, ax_bot_mid, ax_bot_right):
    ax_tmp.axis("off")

  all_v = b["all_valid_vals"]
  tot_n = b["total_n"]
  s_mean = b["sample_mean"]
  s_ov = b["std_overall"]
  s_wi = b["std_within"]
  p_lsl, p_target, p_usl = b["lsl"], b["target"], b["usl"]

  use_manual_x = (
      "Manual" in str(x_mode_opt)
      and xmin_val is not None
      and xmax_val is not None
      and float(xmin_val) < float(xmax_val)
  )

  if use_manual_x:
    x_min_c = float(xmin_val)
    x_max_c = float(xmax_val)
    in_range_v = all_v[(all_v >= x_min_c) & (all_v <= x_max_c)]
    hist_v = in_range_v if len(in_range_v) >= 2 else all_v
  else:
    span = max(p_usl - p_lsl, 1e-6)
    x_min_c = min(p_lsl - 0.18 * span, float(np.min(all_v)) - 0.08 * span)
    x_max_c = max(p_usl + 0.18 * span, float(np.max(all_v)) + 0.08 * span)
    hist_v = all_v

  bins_count = min(38, max(14, int(np.sqrt(max(len(hist_v), 2)) * 0.55)))
  counts, _, _ = ax_mid.hist(
      hist_v,
      bins=bins_count,
      range=(x_min_c, x_max_c) if use_manual_x else None,
      density=True,
      color="#78A2CC",
      edgecolor="#3A5F85",
      linewidth=0.6,
      alpha=0.92,
  )

  x_grid = np.linspace(x_min_c, x_max_c, 500)
  line_ov, line_wi = None, None
  if s_ov > 1e-12:
    (line_ov,) = ax_mid.plot(
        x_grid,
        stats.norm.pdf(x_grid, s_mean, s_ov),
        color="#B91C1C",
        lw=1.8,
        label="Overall",
    )
  if s_wi > 1e-12:
    (line_wi,) = ax_mid.plot(
        x_grid,
        stats.norm.pdf(x_grid, s_mean, s_wi),
        color="#374151",
        lw=1.6,
        ls="--",
        label="Within",
    )

  if x_min_c <= p_lsl <= x_max_c:
    ax_mid.axvline(p_lsl, color="#DC2626", ls="--", lw=1.15)
  if x_min_c <= p_usl <= x_max_c:
    ax_mid.axvline(p_usl, color="#DC2626", ls="--", lw=1.15)
  if x_min_c <= p_target <= x_max_c:
    ax_mid.axvline(p_target, color="#16A34A", ls=":", lw=1.1)

  y_peak = max(
      float(np.max(counts)) if len(counts) else 1.0,
      float(np.max(stats.norm.pdf(x_grid, s_mean, s_wi)))
      if s_wi > 1e-12
      else 1.0,
      1e-6,
  )
  ax_mid.set_xlim(x_min_c, x_max_c)
  ax_mid.set_ylim(0, y_peak * 1.13)
  ax_mid.set_yticks([])
  ax_mid.tick_params(axis="x", labelsize=max(8.8, 9.8 * scale_f), colors="#374151")
  _style_closed_axes(ax_mid, grid_y=False, grid_x=True)

  lbl_sz = max(8.6, 9.3 * scale_f)
  if x_min_c <= p_lsl <= x_max_c:
    ax_mid.text(
        p_lsl,
        y_peak * 1.15,
        f"LSL\n{p_lsl:.2f}",
        color="#DC2626",
        ha="center",
        va="bottom",
        fontsize=lbl_sz,
    )
  if x_min_c <= p_usl <= x_max_c:
    ax_mid.text(
        p_usl,
        y_peak * 1.15,
        f"USL\n{p_usl:.2f}",
        color="#DC2626",
        ha="center",
        va="bottom",
        fontsize=lbl_sz,
    )
  if x_min_c <= p_target <= x_max_c:
    ax_mid.text(
        p_target,
        y_peak * 1.15,
        f"Target\n{p_target:.2f}",
        color="#15803D",
        ha="center",
        va="bottom",
        fontsize=lbl_sz,
    )

  left_text = (
      f"Process Data\n----------------------\n"
      f"LSL          {p_lsl:.4f}\nTarget       {p_target:.4f}\nUSL          {p_usl:.4f}\n"
      f"Mean         {s_mean:.4f}\nSample N     {tot_n}\nValid Rows   {len(b['df_clean'])}\n"
      f"Subgroup     {len(b['cols'])}\nStDev(Ov)    {s_ov:.5f}\nStDev(Wi)    {s_wi:.5f}"
  )
  ax_left.text(
      0.96,
      0.96,
      left_text,
      transform=ax_left.transAxes,
      va="top",
      ha="right",
      fontsize=font_panel,
      fontfamily="monospace",
      color="#1E293B",
  )

  right_text = (
      f"Overall Capability\n------------------\n"
      f"Pp        {b['pp']:.2f}\nPPL       {b['ppl']:.2f}\nPPU       {b['ppu']:.2f}\nPpk       {b['ppk']:.2f}\n\n"
      f"Potential (Within)\n------------------\n"
      f"Cp        {b['cp']:.2f}\nCPL       {b['cpl']:.2f}\nCPU       {b['cpu']:.2f}\nCpk       {b['cpk']:.2f}"
  )
  ax_right.text(
      0.05,
      0.96,
      right_text,
      transform=ax_right.transAxes,
      va="top",
      ha="left",
      fontsize=font_panel,
      fontfamily="monospace",
      color="#1E293B",
  )

  handles_leg = [h for h in (line_ov, line_wi) if h is not None]
  if handles_leg:
    ax_bot_right.legend(
        handles=handles_leg,
        loc="upper left",
        bbox_to_anchor=(0.04, 0.96),
        fontsize=max(8.8, font_panel),
        labelspacing=0.35,
        borderpad=0.35,
    )

  ppm_text = (
      f"Performance (PPM)        Observed    Exp. Overall    Exp. Within\n"
      f"----------------------------------------------------------------\n"
      f"PPM < LSL               {b['obs_lt_lsl']:9.2f}       {b['exp_ov_lt_lsl']:9.2f}      {b['exp_wi_lt_lsl']:9.2f}\n"
      f"PPM > USL               {b['obs_gt_usl']:9.2f}       {b['exp_ov_gt_usl']:9.2f}      {b['exp_wi_gt_usl']:9.2f}\n"
      f"Total PPM               {b['obs_total']:9.2f}       {b['exp_ov_total']:9.2f}      {b['exp_wi_total']:9.2f}"
  )
  ax_bot_mid.text(
      0.5,
      0.94,
      ppm_text,
      transform=ax_bot_mid.transAxes,
      va="top",
      ha="center",
      fontsize=max(8.2, font_panel * 0.96),
      fontfamily="monospace",
      color="#1E293B",
      bbox=dict(
          boxstyle="round,pad=0.38", facecolor="#F8FAFC", edgecolor="#E2E8F0"
      ),
  )

  fig.suptitle(
      title_str,
      fontsize=font_title,
      fontweight="bold",
      y=0.96,
      fontproperties=FONT_PROP,
  )
  plt.subplots_adjust(left=0.025, right=0.975, top=0.835, bottom=0.045)
  return save_fig_with_border(fig, show_outer_border, use_tight=False)


@st.cache_data(show_spinner=False)
def cached_box_png(
    data_fp,
    b,
    title_str,
    w_in,
    h_in,
    show_outliers,
    show_median_val,
    show_mean_val,
    decimals,
    show_outer_border,
    dpi_val=DPI_STD,
):
  fig, ax = plt.subplots(figsize=(w_in, h_in), dpi=int(dpi_val))
  df_c = b["df_clean"]
  p_cols = b["cols"]
  p_lsl, p_target, p_usl = b["lsl"], b["target"], b["usl"]

  box_data = [
      arr if len(arr) > 0 else np.array([p_target], dtype=float)
      for arr in (df_c[c].dropna().to_numpy(dtype=float) for c in p_cols)
  ]
  box_labels = [str(c) for c in p_cols]
  n_boxes = len(box_data)
  box_width = 0.42 if n_boxes <= 15 else 0.36

  ax.boxplot(
      box_data,
      tick_labels=box_labels,
      patch_artist=True,
      showfliers=show_outliers,
      widths=box_width,
      boxprops=dict(facecolor="#78A2CC", edgecolor="#2B4C7E", linewidth=1.0),
      medianprops=dict(color="#111827", linewidth=1.0),
      whiskerprops=dict(color="#2B4C7E", linewidth=1.0),
      capprops=dict(color="#2B4C7E", linewidth=1.0),
  )

  ax.axhline(p_usl, color="#DC2626", ls="--", lw=1.15)
  ax.axhline(p_target, color="#DC2626", ls="--", lw=1.0, alpha=0.7)
  ax.axhline(p_lsl, color="#DC2626", ls="--", lw=1.15)

  width_scale = min(w_in / 11.0, 1.15)
  if show_median_val or show_mean_val:
    label_font_size = (
        9.5 if n_boxes <= 12 else (8.2 if n_boxes <= 22 else 7.2)
    ) * width_scale
    x_offset = box_width * 0.54
    fmt_str = f"{{:.{decimals}f}}"
    y_min_cur, y_max_cur = ax.get_ylim()
    y_span_cur = max(y_max_cur - y_min_cur, 1e-6)

    for idx, arr in enumerate(box_data):
      x_pos = (idx + 1) + x_offset
      med_v = float(np.median(arr)) if show_median_val else None
      mean_v = float(np.mean(arr)) if show_mean_val else None
      if show_median_val and show_mean_val:
        min_gap = y_span_cur * 0.036
        y_med_txt, y_mean_txt = med_v, mean_v
        if abs(y_mean_txt - y_med_txt) < min_gap:
          if y_mean_txt >= y_med_txt:
            y_mean_txt = med_v + min_gap * 0.6
            y_med_txt = med_v - min_gap * 0.6
          else:
            y_mean_txt = med_v - min_gap * 0.6
            y_med_txt = med_v + min_gap * 0.6
        ax.text(
            x_pos,
            y_med_txt,
            f"Med:{fmt_str.format(med_v)}",
            va="center",
            ha="left",
            fontsize=label_font_size,
            color="#000000",
        )
        ax.text(
            x_pos,
            y_mean_txt,
            f"Avg:{fmt_str.format(mean_v)}",
            va="center",
            ha="left",
            fontsize=label_font_size,
            color="#000000",
        )
      elif show_median_val:
        ax.text(
            x_pos,
            med_v,
            fmt_str.format(med_v),
            va="center",
            ha="left",
            fontsize=label_font_size,
            color="#000000",
        )
      elif show_mean_val:
        ax.text(
            x_pos,
            mean_v,
            fmt_str.format(mean_v),
            va="center",
            ha="left",
            fontsize=label_font_size,
            color="#000000",
        )
    ax.set_xlim(0.4, n_boxes + 1.1)

  ax_r = ax.twinx()
  ax_r.set_ylim(ax.get_ylim())
  for side in ("top", "right", "left", "bottom"):
    ax_r.spines[side].set_visible(True)
    ax_r.spines[side].set_color("#9CA3AF")
    ax_r.spines[side].set_linewidth(0.95)
  ax_r.set_yticks([p_lsl, p_target, p_usl])
  ax_r.set_yticklabels(
      [f"{p_lsl}", f"{p_target}", f"{p_usl}"],
      color="#DC2626",
      fontsize=9.5,
  )

  ax.set_title(
      title_str,
      fontsize=max(13.0, 14.8 * width_scale),
      fontweight="bold",
      pad=12,
      fontproperties=FONT_PROP,
  )
  ax.set_ylabel("Value", fontsize=11.0, color="#374151")
  ax.tick_params(
      axis="x",
      rotation=45 if len(box_labels) > 5 else 0,
      labelsize=9.8,
      colors="#374151",
  )
  ax.tick_params(axis="y", labelsize=9.8, colors="#374151")
  for lbl in ax.get_xticklabels():
    lbl.set_fontproperties(FONT_PROP)
  _style_closed_axes(ax, grid_y=True, grid_x=False)
  plt.tight_layout(pad=1.2)
  return save_fig_with_border(fig, show_outer_border, use_tight=False)


def _apply_full_legend(
    ax, handles, labels, w_in, h_in, legend_position="right", extra_bottom_offset=0.0
):
  n_items = len(handles)
  if n_items == 0:
    return
  leg_fs = 8.8 if n_items > 24 else 9.5
  title_fs = 10.2
  if legend_position == "bottom":
    y_anchor = -0.22 - max(0.0, float(extra_bottom_offset))
    leg = ax.legend(
        handles,
        labels,
        title="Variables" if n_items <= 45 else f"Variables ({n_items})",
        bbox_to_anchor=(0.5, y_anchor),
        loc="upper center",
        ncol=min(4, max(1, n_items)),
        prop=FONT_PROP,
        fontsize=max(8.2, leg_fs - 0.4),
        labelspacing=0.28,
        columnspacing=1.0,
        handlelength=1.6,
        handletextpad=0.4,
        borderpad=0.35,
        frameon=True,
        facecolor="white",
        edgecolor="#D1D5DB",
    )
  else:
    n_cols_right = 2 if n_items > 26 else 1
    sp = 0.22 if n_items > 24 else (0.28 if n_items > 14 else 0.42)
    leg = ax.legend(
        handles,
        labels,
        title="Variables" if n_items <= 45 else f"Variables ({n_items})",
        bbox_to_anchor=(1.015, 1.0),
        loc="upper left",
        ncol=n_cols_right,
        prop=FONT_PROP,
        fontsize=max(8.2, leg_fs - 0.4),
        labelspacing=sp,
        columnspacing=0.8,
        handlelength=1.6,
        handletextpad=0.4,
        borderpad=0.35,
        frameon=True,
        facecolor="white",
        edgecolor="#D1D5DB",
    )
  leg.get_title().set_fontsize(title_fs)
  leg.get_title().set_fontproperties(FONT_PROP)


@st.cache_data(show_spinner=False)
def cached_time_series_png(
    data_fp,
    b,
    title_str,
    w_in,
    h_in,
    x_mode_opt,
    y_mode_opt,
    ymin_val,
    ymax_val,
    show_outer_border,
    color_by_batch=False,
    show_batch_markers=False,
    show_all_boundary_lines=True,
    shorten_labels=True,
    min_px_gap=16.0,
    stagger_levels=2,
    legend_position="right",
    show_date_groups=True,
    dpi_val=DPI_STD,
):
  fig, ax = plt.subplots(figsize=(w_in, h_in), dpi=int(dpi_val))
  df_c = b["df_clean"]
  p_cols = b["cols"]
  p_lsl, p_target, p_usl = b["lsl"], b["target"], b["usl"]

  if "Row Index" in x_mode_opt and "Row_Index" in df_c.columns:
    x_seq = df_c["Row_Index"].to_numpy(dtype=int)
    x_label_text = "Original Row Index"
  else:
    x_seq = np.arange(1, len(df_c) + 1)
    x_label_text = "Filtered Sequence Index (1..N)"

  has_batch_col = color_by_batch and ("_Batch_ID_" in df_c.columns)
  batch_arr = df_c["_Batch_ID_"].astype(str).to_numpy() if has_batch_col else None

  if has_batch_col and batch_arr is not None and len(batch_arr) > 0:
    ordered_b = list(dict.fromkeys(str(bv) for bv in batch_arr))
    palette_b = _get_batch_palette(len(ordered_b))
    b_cmap = {
        bn: palette_b[i % len(palette_b)] for i, bn in enumerate(ordered_b)
    }
    for idx, col_name in enumerate(p_cols):
      y_col = df_c[col_name].to_numpy(dtype=float)
      for b_name in ordered_b:
        b_mask = batch_arr == b_name
        ax.plot(
            x_seq[b_mask],
            y_col[b_mask],
            color=b_cmap[b_name],
            lw=1.1,
            alpha=0.82 if idx == 0 else 0.55,
        )
  else:
    markers = ["o", "s", "D", "^", "v", "<", ">", "p", "h", "X"]
    palette = _get_distinct_palette(len(p_cols))
    step_mark = max(1, len(x_seq) // 120)
    for idx, col_name in enumerate(p_cols):
      y_col = df_c[col_name].to_numpy(dtype=float)
      ax.plot(
          x_seq,
          y_col,
          color=palette[idx],
          lw=1.15,
          marker=markers[idx % len(markers)],
          markersize=3.6,
          markevery=step_mark,
          alpha=0.88,
          label=str(col_name),
      )

  ax.axhline(p_usl, color="#DC2626", ls="--", lw=1.15)
  ax.axhline(p_target, color="#DC2626", ls="--", lw=1.0, alpha=0.7)
  ax.axhline(p_lsl, color="#DC2626", ls="--", lw=1.15)

  if (
      "Manual" in y_mode_opt
      and ymin_val is not None
      and ymax_val is not None
      and ymin_val < ymax_val
  ):
    ax.set_ylim(ymin_val, ymax_val)

  extra_h, extra_l, batch_bot_offset = [], [], 0.0
  if has_batch_col:
    extra_h, extra_l, batch_bot_offset = _overlay_batch_colors_and_labels(
        ax,
        x_seq,
        batch_arr,
        plot_kind="ts",
        y_vals=None,
        show_markers=show_batch_markers,
        show_all_lines=show_all_boundary_lines,
        shorten_labels=shorten_labels,
        min_px_gap=min_px_gap,
        stagger_levels=stagger_levels,
        show_date_groups=show_date_groups,
    )

  width_scale = min(w_in / 11.0, 1.15)
  ax.set_title(
      title_str,
      fontsize=max(13.0, 15.0 * width_scale),
      fontweight="bold",
      pad=13,
      fontproperties=FONT_PROP,
  )
  if has_batch_col and show_batch_markers:
    ax.set_xticks([])
    ax.tick_params(
        axis="x", which="both", bottom=False, top=False, labelbottom=False
    )
  else:
    ax.set_xlabel(x_label_text, fontsize=11.0, color="#374151")
  ax.set_ylabel("Value", fontsize=11.0, color="#374151")
  ax.tick_params(axis="y", labelsize=9.8, colors="#374151")
  _style_closed_axes(ax, grid_y=True, grid_x=True)

  handles, labels_ts = ax.get_legend_handles_labels()
  if extra_h:
    handles = list(handles) + extra_h
    labels_ts = list(labels_ts) + extra_l
  extra_bot = (
      (batch_bot_offset + (0.08 if legend_position == "bottom" else 0.02))
      if (has_batch_col and show_batch_markers)
      else 0.0
  )
  _apply_full_legend(
      ax,
      handles,
      labels_ts,
      w_in,
      h_in,
      legend_position=legend_position,
      extra_bottom_offset=extra_bot,
  )

  if has_batch_col and show_batch_markers:
    bottom_margin = min(
        0.72,
        0.22
        + 0.085 * max(int(stagger_levels), 1)
        + (0.12 if show_date_groups else 0.0)
        + (0.12 if legend_position == "bottom" else 0.0),
    )
  else:
    bottom_margin = 0.24 if legend_position == "bottom" else 0.12
  plt.subplots_adjust(bottom=bottom_margin)
  plt.tight_layout(rect=[0.0, max(0.0, bottom_margin - 0.10), 1.0, 1.0], pad=1.0)
  return save_fig_with_border(fig, show_outer_border, use_tight=True)


@st.cache_data(show_spinner=False)
def cached_scatter_series_png(
    data_fp,
    b,
    title_str,
    w_in,
    h_in,
    x_mode_opt,
    y_mode_opt,
    ymin_val,
    ymax_val,
    point_size,
    show_outer_border,
    color_by_batch=False,
    show_batch_markers=False,
    show_all_boundary_lines=True,
    shorten_labels=True,
    min_px_gap=16.0,
    stagger_levels=2,
    legend_position="right",
    show_date_groups=True,
    dpi_val=DPI_STD,
):
  fig, ax = plt.subplots(figsize=(w_in, h_in), dpi=int(dpi_val))
  df_c = b["df_clean"]
  p_cols = b["cols"]
  p_lsl, p_target, p_usl = b["lsl"], b["target"], b["usl"]

  if "Row Index" in x_mode_opt and "Row_Index" in df_c.columns:
    x_seq = df_c["Row_Index"].to_numpy(dtype=int)
    x_label_text = "Original Row Index"
  else:
    x_seq = np.arange(1, len(df_c) + 1)
    x_label_text = "Filtered Sequence Index (1..N)"

  n_pts = len(x_seq)
  pt_s = (
      (5.0 if n_pts > 5000 else (7.5 if n_pts > 1500 else 11.5))
      if point_size is None
      else float(point_size)
  )

  has_batch_col = color_by_batch and ("_Batch_ID_" in df_c.columns)
  batch_arr = df_c["_Batch_ID_"].astype(str).to_numpy() if has_batch_col else None

  if has_batch_col and batch_arr is not None and len(batch_arr) > 0:
    ordered_b = list(dict.fromkeys(str(bv) for bv in batch_arr))
    palette_b = _get_batch_palette(len(ordered_b))
    b_cmap = {
        bn: palette_b[i % len(palette_b)] for i, bn in enumerate(ordered_b)
    }
    for col_name in p_cols:
      y_col = df_c[col_name].to_numpy(dtype=float)
      for b_name in ordered_b:
        b_mask = batch_arr == b_name
        ax.scatter(
            x_seq[b_mask],
            y_col[b_mask],
            color=b_cmap[b_name],
            marker="o",
            s=pt_s,
            alpha=0.72,
            edgecolors="none",
        )
  else:
    markers = ["o", "s", "D", "^", "v", "<", ">", "p", "h", "X"]
    palette = _get_distinct_palette(len(p_cols))
    for idx, col_name in enumerate(p_cols):
      y_col = df_c[col_name].to_numpy(dtype=float)
      ax.scatter(
          x_seq,
          y_col,
          color=palette[idx],
          marker=markers[idx % len(markers)],
          s=pt_s,
          alpha=0.76,
          edgecolors="none",
          label=str(col_name),
      )

  ax.axhline(p_usl, color="#DC2626", ls="--", lw=1.15)
  ax.axhline(p_target, color="#DC2626", ls="--", lw=1.0, alpha=0.7)
  ax.axhline(p_lsl, color="#DC2626", ls="--", lw=1.15)

  if (
      "Manual" in y_mode_opt
      and ymin_val is not None
      and ymax_val is not None
      and ymin_val < ymax_val
  ):
    ax.set_ylim(ymin_val, ymax_val)

  extra_h, extra_l, batch_bot_offset = [], [], 0.0
  if has_batch_col:
    extra_h, extra_l, batch_bot_offset = _overlay_batch_colors_and_labels(
        ax,
        x_seq,
        batch_arr,
        plot_kind="scatter",
        y_vals=None,
        show_markers=show_batch_markers,
        show_all_lines=show_all_boundary_lines,
        shorten_labels=shorten_labels,
        min_px_gap=min_px_gap,
        stagger_levels=stagger_levels,
        show_date_groups=show_date_groups,
    )

  width_scale = min(w_in / 11.0, 1.15)
  ax.set_title(
      title_str,
      fontsize=max(13.0, 15.0 * width_scale),
      fontweight="bold",
      pad=13,
      fontproperties=FONT_PROP,
  )
  if has_batch_col and show_batch_markers:
    ax.set_xticks([])
    ax.tick_params(
        axis="x", which="both", bottom=False, top=False, labelbottom=False
    )
  else:
    ax.set_xlabel(x_label_text, fontsize=11.0, color="#374151")
  ax.set_ylabel("Value", fontsize=11.0, color="#374151")
  ax.tick_params(axis="y", labelsize=9.8, colors="#374151")
  _style_closed_axes(ax, grid_y=True, grid_x=True)

  handles, labels_sc = ax.get_legend_handles_labels()
  if extra_h:
    handles = list(handles) + extra_h
    labels_sc = list(labels_sc) + extra_l
  extra_bot = (
      (batch_bot_offset + (0.08 if legend_position == "bottom" else 0.02))
      if (has_batch_col and show_batch_markers)
      else 0.0
  )
  _apply_full_legend(
      ax,
      handles,
      labels_sc,
      w_in,
      h_in,
      legend_position=legend_position,
      extra_bottom_offset=extra_bot,
  )

  if has_batch_col and show_batch_markers:
    bottom_margin = min(
        0.72,
        0.22
        + 0.085 * max(int(stagger_levels), 1)
        + (0.12 if show_date_groups else 0.0)
        + (0.12 if legend_position == "bottom" else 0.0),
    )
  else:
    bottom_margin = 0.24 if legend_position == "bottom" else 0.12
  plt.subplots_adjust(bottom=bottom_margin)
  plt.tight_layout(rect=[0.0, max(0.0, bottom_margin - 0.10), 1.0, 1.0], pad=1.0)
  return save_fig_with_border(fig, show_outer_border, use_tight=True)


@st.cache_data(show_spinner=False)
def cached_row_mean_png(
    data_fp,
    b,
    title_str,
    w_in,
    h_in,
    x_mode_opt,
    y_mode_opt,
    ymin_val,
    ymax_val,
    show_outer_border,
    lang="zh",
    color_by_batch=False,
    show_batch_markers=False,
    show_all_boundary_lines=True,
    shorten_labels=True,
    min_px_gap=16.0,
    stagger_levels=2,
    show_date_groups=True,
    dpi_val=DPI_STD,
):
  fig, ax = plt.subplots(figsize=(w_in, h_in), dpi=int(dpi_val))
  fig.patch.set_facecolor("white")
  ax.set_facecolor("white")

  df_c = b["df_clean"]
  p_lsl, p_target, p_usl = b["lsl"], b["target"], b["usl"]

  if "Row Index" in x_mode_opt and "Row_Index" in df_c.columns:
    x_seq = df_c["Row_Index"].to_numpy(dtype=int)
  else:
    x_seq = np.arange(1, len(df_c) + 1)

  y_mean_series = df_c["_Row_Mean_"].to_numpy(dtype=float)

  c_target = "#4472C4"
  c_usl = "#ED7D31"
  c_lsl = "#A5A5A5"
  c_mean = "#FFC000"
  c_text = "#595959"
  c_grid = "#D9D9D9"

  ax.plot(
      x_seq,
      np.full_like(x_seq, p_target, dtype=float),
      color=c_target,
      lw=1.85,
      zorder=2,
  )
  ax.plot(
      x_seq,
      np.full_like(x_seq, p_usl, dtype=float),
      color=c_usl,
      lw=1.85,
      zorder=2,
  )
  ax.plot(
      x_seq,
      np.full_like(x_seq, p_lsl, dtype=float),
      color=c_lsl,
      lw=1.85,
      zorder=2,
  )

  has_batch_col = color_by_batch and ("_Batch_ID_" in df_c.columns)
  batch_arr = df_c["_Batch_ID_"].astype(str).to_numpy() if has_batch_col else None

  if not has_batch_col:
    ax.plot(
        x_seq,
        y_mean_series,
        color=c_mean,
        lw=2.05,
        solid_joinstyle="miter",
        solid_capstyle="butt",
        zorder=3,
    )

  if (
      "Manual" in y_mode_opt
      and ymin_val is not None
      and ymax_val is not None
      and ymin_val < ymax_val
  ):
    ax.set_ylim(ymin_val, ymax_val)
  else:
    vals_all = np.concatenate([
        y_mean_series,
        np.array([p_lsl, p_target, p_usl], dtype=float),
    ])
    v_min = float(np.nanmin(vals_all))
    v_max = float(np.nanmax(vals_all))
    v_span = max(v_max - v_min, 1e-6)
    ax.set_ylim(v_min - 0.08 * v_span, v_max + 0.09 * v_span)

  if len(x_seq) >= 2 and x_seq[-1] > x_seq[0]:
    ax.set_xlim(x_seq[0], x_seq[-1])

  extra_h, _, batch_bot_offset = [], [], 0.0
  if has_batch_col:
    extra_h, _, batch_bot_offset = _overlay_batch_colors_and_labels(
        ax,
        x_seq,
        batch_arr,
        plot_kind="mean",
        y_vals=y_mean_series,
        show_markers=show_batch_markers,
        show_all_lines=show_all_boundary_lines,
        shorten_labels=shorten_labels,
        min_px_gap=min_px_gap,
        stagger_levels=stagger_levels,
        show_date_groups=show_date_groups,
    )

  for side in ("top", "right", "left"):
    ax.spines[side].set_visible(False)
  ax.spines["bottom"].set_visible(True)
  ax.spines["bottom"].set_color(c_grid)
  ax.spines["bottom"].set_linewidth(0.75)

  ax.yaxis.grid(True, linestyle="-", linewidth=0.7, color=c_grid)
  ax.xaxis.grid(False)
  ax.set_axisbelow(True)

  scale_f = min(max(w_in / 11.5, 0.85), 1.15)
  tick_fs = 8.6 * scale_f
  title_fs = 12.6 * scale_f
  leg_fs = 9.0 * scale_f

  ax.tick_params(axis="y", labelsize=tick_fs, colors=c_text, length=0, pad=6)
  ax.tick_params(axis="x", labelsize=tick_fs, colors=c_text, length=0, pad=5)

  if has_batch_col and show_batch_markers:
    ax.set_xticks([])
    ax.tick_params(
        axis="x", which="both", bottom=False, top=False, labelbottom=False
    )
  elif len(x_seq) > 1:
    max_labels = max(16, min(48, int(w_in * 3.4)))
    step = max(1, int(np.ceil(len(x_seq) / max_labels)))
    tick_idx = list(range(0, len(x_seq) - 1, step))
    if (len(x_seq) - 1) not in tick_idx:
      tick_idx.append(len(x_seq) - 1)
    ax.set_xticks([x_seq[i] for i in tick_idx])
    ax.set_xticklabels(
        [str(x_seq[i]) for i in tick_idx],
        rotation=90,
        ha="center",
        va="top",
        fontsize=tick_fs,
        color=c_text,
    )

  ax.set_title(
      title_str,
      fontsize=title_fs,
      fontweight="normal",
      color=c_text,
      pad=12,
      fontproperties=FONT_PROP,
  )

  if lang == "zh":
    leg_items = [
        Line2D([0], [0], color=c_target, lw=2.2, label="目标值"),
        Line2D([0], [0], color=c_usl, lw=2.2, label="规格上限"),
        Line2D([0], [0], color=c_lsl, lw=2.2, label="规格下限"),
    ]
  else:
    leg_items = [
        Line2D([0], [0], color=c_target, lw=2.2, label="Target"),
        Line2D([0], [0], color=c_usl, lw=2.2, label="USL"),
        Line2D([0], [0], color=c_lsl, lw=2.2, label="LSL"),
    ]
  if not has_batch_col:
    leg_items.append(
        Line2D(
            [0],
            [0],
            color=c_mean,
            lw=2.4,
            label="平均值" if lang == "zh" else "Mean",
        )
    )
  else:
    leg_items.extend(extra_h)

  leg_y = (
      -(batch_bot_offset + 0.05)
      if (has_batch_col and show_batch_markers)
      else -0.14
  )
  leg = ax.legend(
      handles=leg_items,
      loc="upper center",
      bbox_to_anchor=(0.5, leg_y),
      ncol=min(5, max(3, len(leg_items))),
      frameon=False,
      prop=FONT_PROP,
      fontsize=leg_fs,
      handlelength=1.15,
      handletextpad=0.45,
      columnspacing=1.35,
  )
  for txt in leg.get_texts():
    txt.set_color(c_text)

  bottom_margin = (
      min(
          0.72,
          0.20
          + 0.085 * max(int(stagger_levels), 1)
          + (0.12 if show_date_groups else 0.0),
      )
      if (has_batch_col and show_batch_markers)
      else 0.16
  )
  plt.subplots_adjust(bottom=bottom_margin)
  plt.tight_layout(rect=[0.0, max(0.0, bottom_margin - 0.12), 1.0, 1.0], pad=0.85)
  return save_fig_with_border(fig, show_outer_border, use_tight=True)


# ==================== V2.0 专属绘图函数 ====================
@st.cache_data(show_spinner=False)
def cached_v2_grouped_histogram_png(
    batch_labels_all,
    p_batch_dict,
    title_str,
    bins_num,
    y_metric,
    show_normal_fit,
    show_spec_lines,
    show_outer_border,
    x_mode_opt="Auto",
    xmin_val=None,
    xmax_val=None,
    lang="zh",
    color_by_batch=False,
    dpi_val=DPI_STD,
):
  active_labels = [lbl for lbl in batch_labels_all if lbl in p_batch_dict]
  first_b = p_batch_dict[active_labels[0]]
  p_lsl, p_target, p_usl = first_b["lsl"], first_b["target"], first_b["usl"]

  fig, ax = plt.subplots(figsize=(11.8, 6.0), dpi=int(dpi_val))
  _style_closed_axes(ax, grid_y=True, grid_x=False)

  all_concat = np.concatenate(
      [p_batch_dict[lbl]["all_valid_vals"] for lbl in active_labels]
  )
  use_manual_x = (
      "Manual" in str(x_mode_opt)
      and xmin_val is not None
      and xmax_val is not None
      and float(xmin_val) < float(xmax_val)
  )

  if use_manual_x:
    x_min_d, x_max_d = float(xmin_val), float(xmax_val)
  else:
    x_min_d, x_max_d = float(np.min(all_concat)), float(np.max(all_concat))
    if x_max_d <= x_min_d:
      x_max_d = x_min_d + 1.0

  bin_edges = np.linspace(x_min_d, x_max_d, int(bins_num) + 1)
  bin_width = bin_edges[1] - bin_edges[0]
  is_density = "Density" in y_metric or "密度" in y_metric

  max_y_val = 1.0
  x_curve = np.linspace(x_min_d, x_max_d, 400)
  palette_b = _get_batch_palette(len(active_labels))

  for idx, lbl in enumerate(active_labels):
    b = p_batch_dict[lbl]
    vals_raw = b["all_valid_vals"]
    vals_in = (
        vals_raw[(vals_raw >= x_min_d) & (vals_raw <= x_max_d)]
        if use_manual_x
        else vals_raw
    )
    vals_plot = vals_in if len(vals_in) >= 1 else vals_raw
    if color_by_batch:
      col_fill = palette_b[idx % len(palette_b)]
      col_edge = BATCH_EDGE_COLORS[idx % len(BATCH_EDGE_COLORS)]
    else:
      col_fill = "#78A2CC"
      col_edge = "#2B4C7E"

    counts_arr, _, _ = ax.hist(
        vals_plot,
        bins=bin_edges,
        density=is_density,
        color=col_fill,
        edgecolor=col_edge,
        linewidth=0.8,
        alpha=0.46,
        label=f"{lbl} (N={len(vals_raw)}, μ={b['sample_mean']:.3f})",
    )
    if len(counts_arr) > 0:
      max_y_val = max(max_y_val, float(np.max(counts_arr)))

    if show_normal_fit and len(vals_raw) >= 2:
      mu_v = float(np.mean(vals_raw))
      sd_v = float(np.std(vals_raw, ddof=1))
      if sd_v > 1e-12:
        pdf_y = stats.norm.pdf(x_curve, mu_v, sd_v)
        curve_y = pdf_y if is_density else pdf_y * len(vals_plot) * bin_width
        max_y_val = max(max_y_val, float(np.max(curve_y)))
        fit_tag = "正态拟合" if lang == "zh" else "Normal Fit"
        ax.plot(
            x_curve,
            curve_y,
            color=col_edge,
            lw=1.9,
            ls="-",
            alpha=0.92,
            label=f"{lbl} {fit_tag} (σ={sd_v:.4f})",
        )

  if show_spec_lines:
    if x_min_d <= p_lsl <= x_max_d:
      ax.axvline(
          p_lsl, color="#DC2626", ls="--", lw=1.2, label=f"LSL ({p_lsl})"
      )
    if x_min_d <= p_target <= x_max_d:
      ax.axvline(
          p_target,
          color="#16A34A",
          ls="-.",
          lw=1.1,
          label=f"Target ({p_target})",
      )
    if x_min_d <= p_usl <= x_max_d:
      ax.axvline(
          p_usl, color="#DC2626", ls="--", lw=1.2, label=f"USL ({p_usl})"
      )

  ax.set_xlim(x_min_d, x_max_d)
  ax.set_ylim(0, max_y_val * 1.12)
  ax.set_title(
      title_str,
      fontsize=14.5,
      fontweight="bold",
      pad=13,
      fontproperties=FONT_PROP,
  )
  ax.set_xlabel(
      "测量值" if lang == "zh" else "Value",
      fontsize=11.0,
      color="#374151",
      fontproperties=FONT_PROP,
  )
  ax.set_ylabel(
      ("概率密度" if is_density else "频数")
      if lang == "zh"
      else ("Density" if is_density else "Count"),
      fontsize=11.0,
      color="#374151",
      fontproperties=FONT_PROP,
  )
  ax.tick_params(axis="both", labelsize=10.0, colors="#374151")
  ax.legend(
      prop=FONT_PROP,
      fontsize=9.4,
      loc="upper right",
      labelspacing=0.32,
      borderpad=0.4,
      frameon=True,
      facecolor="white",
      edgecolor="#D1D5DB",
  )
  plt.tight_layout()
  return save_fig_with_border(fig, show_outer_border, use_tight=True)


@st.cache_data(show_spinner=False)
def cached_v2_multi_batch_comparison_png(
    batch_labels_all,
    p_batch_dict,
    title_str,
    show_outer_border,
    lang="zh",
    color_by_batch=False,
    dpi_val=DPI_STD,
):
  active_labels = [lbl for lbl in batch_labels_all if lbl in p_batch_dict]
  first_b = p_batch_dict[active_labels[0]]
  p_lsl, p_target, p_usl = first_b["lsl"], first_b["target"], first_b["usl"]

  fig = plt.figure(figsize=(12.6, 6.4), dpi=int(dpi_val))
  gs = fig.add_gridspec(1, 2, width_ratios=[2.2, 1.25], wspace=0.26)
  ax_dist = fig.add_subplot(gs[0, 0])
  ax_kpi = fig.add_subplot(gs[0, 1])
  _style_closed_axes(ax_dist, grid_y=True, grid_x=False)
  _style_closed_axes(ax_kpi, grid_y=True, grid_x=False)

  span = max(p_usl - p_lsl, 1e-6)
  all_concat = np.concatenate(
      [p_batch_dict[lbl]["all_valid_vals"] for lbl in active_labels]
  )
  x_min = min(p_lsl - 0.15 * span, float(np.min(all_concat)) - 0.05 * span)
  x_max = max(p_usl + 0.15 * span, float(np.max(all_concat)) + 0.05 * span)
  x_grid = np.linspace(x_min, x_max, 400)
  palette_b = _get_batch_palette(len(active_labels))

  for idx, lbl in enumerate(active_labels):
    b = p_batch_dict[lbl]
    col = palette_b[idx % len(palette_b)] if color_by_batch else "#1F64B8"
    s_ov = b["std_overall"]
    if s_ov > 1e-12:
      ax_dist.plot(
          x_grid,
          stats.norm.pdf(x_grid, b["sample_mean"], s_ov),
          color=col,
          lw=2.0,
          label=f"{lbl} (CPK={b['cpk']:.2f}, μ={b['sample_mean']:.3f})",
      )
    ax_dist.axvline(b["sample_mean"], color=col, ls=":", lw=1.1, alpha=0.8)

  ax_dist.axvline(p_lsl, color="#DC2626", ls="--", lw=1.2)
  ax_dist.axvline(p_usl, color="#DC2626", ls="--", lw=1.2)
  ax_dist.axvline(p_target, color="#16A34A", ls="-.", lw=1.1)

  y_top = ax_dist.get_ylim()[1]
  ax_dist.text(
      p_lsl,
      y_top * 0.98,
      f"LSL {p_lsl}",
      color="#DC2626",
      ha="center",
      va="top",
      fontsize=9.0,
  )
  ax_dist.text(
      p_usl,
      y_top * 0.98,
      f"USL {p_usl}",
      color="#DC2626",
      ha="center",
      va="top",
      fontsize=9.0,
  )
  ax_dist.text(
      p_target,
      y_top * 0.98,
      f"Tgt {p_target}",
      color="#15803D",
      ha="center",
      va="top",
      fontsize=9.0,
  )

  ax_dist.set_title(
      "各批次正态分布与中心偏移对比"
      if lang == "zh"
      else "Normal Distribution & Centering Comparison",
      fontsize=11.8,
      fontproperties=FONT_PROP,
  )
  ax_dist.set_xlabel(
      "测量值" if lang == "zh" else "Value",
      fontsize=10.6,
      color="#374151",
      fontproperties=FONT_PROP,
  )
  ax_dist.set_ylabel(
      "概率密度" if lang == "zh" else "Density",
      fontsize=10.6,
      color="#374151",
      fontproperties=FONT_PROP,
  )
  ax_dist.tick_params(axis="both", labelsize=9.8, colors="#374151")
  ax_dist.legend(
      prop=FONT_PROP,
      fontsize=9.2,
      loc="upper left",
      labelspacing=0.3,
      borderpad=0.35,
  )

  x_pos = np.arange(len(active_labels))
  bar_w = 0.34
  cpk_vals = [p_batch_dict[lbl]["cpk"] for lbl in active_labels]
  ppk_vals = [p_batch_dict[lbl]["ppk"] for lbl in active_labels]

  bars1 = ax_kpi.bar(
      x_pos - bar_w / 2,
      cpk_vals,
      width=bar_w,
      color="#1F64B8",
      label="CPK (Within)" if lang == "en" else "CPK (组内)",
  )
  bars2 = ax_kpi.bar(
      x_pos + bar_w / 2,
      ppk_vals,
      width=bar_w,
      color="#93C5FD",
      edgecolor="#154887",
      label="PPK (Overall)" if lang == "en" else "PPK (整体)",
  )
  ax_kpi.axhline(
      1.33,
      color="#16A34A",
      ls="--",
      lw=1.15,
      label="Target 1.33" if lang == "en" else "基准 1.33",
  )
  ax_kpi.axhline(
      1.00,
      color="#DC2626",
      ls=":",
      lw=1.05,
      label="Min 1.00" if lang == "en" else "警戒 1.00",
  )

  for br in list(bars1) + list(bars2):
    h_val = br.get_height()
    if np.isfinite(h_val):
      ax_kpi.text(
          br.get_x() + br.get_width() / 2,
          h_val + 0.03,
          f"{h_val:.2f}",
          ha="center",
          va="bottom",
          fontsize=9.0,
          color="#1E293B",
      )

  ax_kpi.set_xticks(x_pos)
  ax_kpi.set_xticklabels(
      [lbl.split(":")[0] for lbl in active_labels],
      fontsize=9.2 if len(active_labels) > 8 else 9.8,
      rotation=30 if len(active_labels) > 6 else 0,
      color="#374151",
      fontproperties=FONT_PROP,
  )
  ax_kpi.tick_params(axis="y", labelsize=9.8, colors="#374151")
  valid_bars = [v for v in (cpk_vals + ppk_vals) if np.isfinite(v)]
  top_bar_y = max(1.8, (max(valid_bars) * 1.22) if valid_bars else 1.8)
  ax_kpi.set_ylim(0, top_bar_y)
  ax_kpi.set_title(
      "各批次过程能力指数对比"
      if lang == "zh"
      else "CPK / PPK Index Comparison",
      fontsize=11.8,
      fontproperties=FONT_PROP,
  )
  ax_kpi.legend(
      prop=FONT_PROP,
      fontsize=8.8,
      loc="upper right",
      labelspacing=0.28,
      borderpad=0.35,
  )

  fig.suptitle(
      title_str,
      fontsize=14.5,
      fontweight="bold",
      y=0.98,
      fontproperties=FONT_PROP,
  )
  plt.tight_layout(rect=[0, 0, 1, 0.93])
  return save_fig_with_border(fig, show_outer_border, use_tight=True)


@st.cache_data(show_spinner=False)
def cached_v2_multi_batch_mean_trend_png(
    batch_labels_all,
    p_batch_dict,
    title_str,
    show_outer_border,
    lang="zh",
    color_by_batch=False,
    dpi_val=DPI_STD,
):
  active_labels = [lbl for lbl in batch_labels_all if lbl in p_batch_dict]
  first_b = p_batch_dict[active_labels[0]]
  p_lsl, p_target, p_usl = first_b["lsl"], first_b["target"], first_b["usl"]

  fig, ax = plt.subplots(figsize=(13.0, 5.6), dpi=int(dpi_val))
  _style_closed_axes(ax, grid_y=True, grid_x=False)

  max_len = 1
  palette_b = _get_batch_palette(len(active_labels))
  for idx, lbl in enumerate(active_labels):
    y_m = p_batch_dict[lbl]["df_clean"]["_Row_Mean_"].to_numpy(dtype=float)
    x_s = np.arange(1, len(y_m) + 1)
    max_len = max(max_len, len(y_m))
    col_b = palette_b[idx % len(palette_b)] if color_by_batch else "#1F64B8"
    ax.plot(x_s, y_m, color=col_b, lw=1.9, alpha=0.88, label=lbl)

  ax.axhline(
      p_usl, color="#DC2626", ls="--", lw=1.2, label=f"USL ({p_usl})"
  )
  ax.axhline(
      p_target, color="#16A34A", ls="-.", lw=1.1, label=f"Target ({p_target})"
  )
  ax.axhline(
      p_lsl, color="#DC2626", ls="--", lw=1.2, label=f"LSL ({p_lsl})"
  )

  ax.set_xlim(1, max(2, max_len))
  ax.set_title(
      title_str, fontsize=14.0, fontweight="bold", fontproperties=FONT_PROP
  )
  ax.set_xlabel(
      "区间内样本序号 (1..N)" if lang == "zh" else "Sample Index (1..N)",
      fontsize=10.8,
      color="#374151",
      fontproperties=FONT_PROP,
  )
  ax.set_ylabel(
      "行均值" if lang == "zh" else "Row Mean",
      fontsize=10.8,
      color="#374151",
      fontproperties=FONT_PROP,
  )
  ax.tick_params(axis="both", labelsize=9.8, colors="#374151")
  ax.legend(
      prop=FONT_PROP,
      fontsize=9.4,
      ncol=min(4, len(active_labels) + 3),
      labelspacing=0.3,
      borderpad=0.35,
  )
  plt.tight_layout()
  return save_fig_with_border(fig, show_outer_border, use_tight=True)


# ==================== 全量平铺 SPEC 表单辅助 ====================
def _safe_float_from_state(key, fallback):
  if key not in st.session_state:
    return float(fallback)
  val = st.session_state[key]
  if val is None or (isinstance(val, float) and not np.isfinite(val)):
    return float(fallback)
  try:
    return float(val)
  except (TypeError, ValueError):
    return float(fallback)


def _render_flat_spec_editor(
    projects_list,
    dataset_key,
    prefix_tag,
    specs_map,
    reest_callback,
    reest_args_builder,
    lang="zh",
):
  st.caption(t("spec_tip"))
  st.button(
      t("reest_btn"),
      key=f"{prefix_tag}_btn_reest_all_{dataset_key}",
      on_click=reest_callback,
      args=reest_args_builder(projects_list),
      use_container_width=True,
  )

  widget_refs = {}
  validation_errors = []

  for p_name in projects_list:
    pk = f"{dataset_key}::{p_name}"
    base_sp = specs_map[pk]
    l_key = f"{prefix_tag}_spec_lsl_{pk}"
    t_key = f"{prefix_tag}_spec_tgt_{pk}"
    u_key = f"{prefix_tag}_spec_usl_{pk}"

    if l_key not in st.session_state:
      st.session_state[l_key] = float(base_sp["lsl"])
    if t_key not in st.session_state:
      st.session_state[t_key] = float(base_sp["target"])
    if u_key not in st.session_state:
      st.session_state[u_key] = float(base_sp["usl"])

    st.markdown(
        f"<div style='font-size:12.5px;font-weight:600;margin-top:6px;margin-bottom:2px;'>{p_name}</div>",
        unsafe_allow_html=True,
    )
    c1, c2, c3 = st.columns(3)
    l_val = c1.number_input("LSL", format="%.4f", key=l_key)
    t_val = c2.number_input("Target", format="%.4f", key=t_key)
    u_val = c3.number_input("USL", format="%.4f", key=u_key)

    cur_l = _safe_float_from_state(
        l_key, l_val if l_val is not None else base_sp["lsl"]
    )
    cur_t = _safe_float_from_state(
        t_key, t_val if t_val is not None else base_sp["target"]
    )
    cur_u = _safe_float_from_state(
        u_key, u_val if u_val is not None else base_sp["usl"]
    )

    widget_refs[p_name] = (cur_l, cur_t, cur_u)
    if cur_l >= cur_u:
      validation_errors.append(
          f"[{p_name}] "
          + ("LSL 必须小于 USL" if lang == "zh" else "LSL must be < USL")
      )

  for err_msg in validation_errors:
    st.warning(err_msg)

  return widget_refs


def _render_flat_group_names_panel(
    ready_projects,
    confirmed_dict,
    sync_callback,
    btn_key,
    dataset_key,
    lang="zh",
):
  st.markdown(
      "#### " + ("项目组图表名称设定" if lang == "zh" else "Group Chart Titles")
  )
  st.caption(
      "每个项目组只需填一个名称，生成图像时自动拼接为：**自定义名称 + 图表类别**（留空则默认使用项目组名）。"
      if lang == "zh"
      else (
          "Enter one name per group; charts always render as **Custom Name +"
          " Chart Category**."
      )
  )
  n_cols = 2 if len(ready_projects) >= 2 else 1
  grid = st.columns(n_cols)
  for idx_p, p_name in enumerate(ready_projects):
    dk = f"{btn_key}_draft_{p_name}"
    if dk not in st.session_state:
      st.session_state[dk] = confirmed_dict.get(p_name, p_name)
    with grid[idx_p % n_cols]:
      st.text_input(
          f"{p_name} — 自定义名称" if lang == "zh" else f"{p_name} — Custom Name",
          placeholder=p_name,
          key=dk,
      )

  if st.button(
      "确认名称并生成/更新图像" if lang == "zh" else "Apply Names & Update Charts",
      key=f"{btn_key}_apply_{dataset_key}",
      type="primary",
  ):
    sync_callback(ready_projects)
    st.rerun()


# ==============================================================================
#                   版本 1.0：单批 / 多同表头批次纵向堆叠分析
# ==============================================================================
def run_v1_app():
  render_sidebar_mode_switcher("v1")
  lang = st.session_state.get("ui_lang", "zh")
  active_dpi = get_active_dpi()

  def render_v1_header(stacked_info_text=None):
    st.markdown(
        f"<span style='border:1px solid rgba(148,163,184,0.4);"
        f"background:rgba(148,163,184,0.12);font-size:11px;font-weight:600;"
        f"padding:2px 10px;border-radius:999px;'>{t('v1_badge')}</span>",
        unsafe_allow_html=True,
    )
    st.title(t("app_title"))
    st.caption(f"Created by xu · {active_dpi} DPI")
    if stacked_info_text:
      st.markdown(
          f"<div style='border-left:4px solid #64748B;background:rgba(100,116,139,0.08);"
          f"padding:8px 13px;border-radius:0 8px 8px 0;margin:6px 0 12px 0;font-size:13px;'>"
          f"{stacked_info_text}</div>",
          unsafe_allow_html=True,
      )

  st.sidebar.header(t("sec1_v1"))
  uploaded_files = st.sidebar.file_uploader(
      t("up_v1"),
      type=["xlsx", "xls", "csv"],
      accept_multiple_files=True,
      key="v1_uploader",
  )

  if not uploaded_files:
    render_v1_header()
    st.info(t("hint_v1"))
    st.stop()

  file_sheets_list = []
  for f_idx, up_f in enumerate(uploaded_files):
    try:
      s_dict = load_workbook_sheets(up_f.getvalue(), up_f.name)
    except Exception as exc:
      st.error(f"[{up_f.name}] Error: {exc}")
      st.stop()
    file_sheets_list.append(
        {"idx": f_idx, "name": up_f.name, "sheets": s_dict}
    )

  common_sheet_names = [
      sh
      for sh in file_sheets_list[0]["sheets"].keys()
      if all(sh in item["sheets"] for item in file_sheets_list[1:])
  ]
  sheet_options = (
      common_sheet_names
      if common_sheet_names
      else list(file_sheets_list[0]["sheets"].keys())
  )
  selected_sheet = st.sidebar.selectbox(
      t("sheet_sel"), sheet_options, key="v1_sheet_sel"
  )

  stacked_parts = []
  used_sources = []
  source_items_v1 = []
  for item in file_sheets_list:
    s_map = item["sheets"]
    if selected_sheet in s_map:
      part_df = s_map[selected_sheet].copy()
      actual_sh = selected_sheet
    else:
      fallback_sh = list(s_map.keys())[0]
      part_df = s_map[fallback_sh].copy()
      actual_sh = fallback_sh

    part_df = part_df.dropna(how="all").reset_index(drop=True)
    if part_df.empty:
      continue

    src_label = (
        item["name"] if len(s_map) == 1 else f"{item['name']} [{actual_sh}]"
    )
    part_df.insert(0, "File_Row", np.arange(1, len(part_df) + 1))
    part_df.insert(0, "Source_Batch", src_label)
    part_df.insert(0, "_Source_File_", item["name"])
    stacked_parts.append(part_df)
    used_sources.append(f"{src_label} ({len(part_df)})")
    source_items_v1.append({"id": item["name"], "display": item["name"]})

  if not stacked_parts:
    st.error("No valid data found in selected sheet.")
    st.stop()

  df_temp_all = (
      pd.concat(stacked_parts, ignore_index=True)
      .dropna(how="all")
      .reset_index(drop=True)
  )
  files_sig = "||".join(
      f"{it['name']}:{len(it['sheets'])}" for it in file_sheets_list
  )
  dataset_key = f"{files_sig}::{selected_sheet}::{len(df_temp_all)}"

  batch_cfg_v1 = _render_batch_identification_controls(
      prefix_key=f"v1_bcfg_{dataset_key}",
      df_sample=df_temp_all,
      source_items=source_items_v1,
      lang=lang,
      allow_mode=True,
  )

  assigned_temp = _assign_batches_to_df(
      df_temp_all,
      mode_choice=batch_cfg_v1["mode_choice"],
      manual_logic_choice=batch_cfg_v1["manual_logic"],
      file_custom_names=batch_cfg_v1["file_custom_names"],
      time_col=batch_cfg_v1["time_col"],
      time_ranges_cfg=batch_cfg_v1["time_ranges_cfg"],
      default_fallback_label=os.path.splitext(file_sheets_list[0]["name"])[0],
      bucket_mode=batch_cfg_v1["bucket_mode"],
      shift_start_hour=batch_cfg_v1["shift_start_hour"],
      bucket_row_step=batch_cfg_v1["bucket_row_step"],
  )

  seen_b_labels = list(dict.fromkeys(assigned_temp["_Batch_ID_"].astype(str)))
  batch_slice_items = [
      {
          "label": b_lbl,
          "df": assigned_temp[assigned_temp["_Batch_ID_"].astype(str) == b_lbl]
          .copy()
          .reset_index(drop=True),
      }
      for b_lbl in seen_b_labels
  ]

  bucket_sig = (
      f"{batch_cfg_v1['manual_logic']}:{batch_cfg_v1['bucket_mode']}:"
      f"{batch_cfg_v1['shift_start_hour']}:{batch_cfg_v1['time_col']}"
  )
  ordered_slices, _ = _sort_and_adjust_batches(
      batch_items=batch_slice_items,
      prefix_key=f"v1_bsort_{dataset_key}_{bucket_sig}",
      lang=lang,
      time_anchor="min",
  )

  final_batch_order = [str(it["label"]) for it in ordered_slices]
  df_raw = (
      pd.concat([it["df"] for it in ordered_slices], ignore_index=True)
      .dropna(how="all")
      .reset_index(drop=True)
  )
  df_raw.insert(0, "Row_Index", np.arange(1, len(df_raw) + 1))
  df_raw["_Batch_ID_"] = pd.Categorical(
      df_raw["_Batch_ID_"].astype(str),
      categories=final_batch_order,
      ordered=True,
  )

  stacked_banner = None
  if (
      len(stacked_parts) > 1
      or len(final_batch_order) > 1
      or batch_cfg_v1["mode_choice"] == "manual"
  ):
    b_summary_str = " → ".join(final_batch_order[:12]) + (
        f" 等共 {len(final_batch_order)} 个批次"
        if len(final_batch_order) > 12
        else ""
    )
    if lang == "zh":
      stacked_banner = (
          f"<strong>多批次堆叠合并状态：</strong>已将"
          f" <strong>{len(stacked_parts)} 个文件</strong> 纵向堆叠，"
          f"合计 <strong>{len(df_raw)} 行</strong>（{' → '.join(used_sources)}）；"
          f"当前批次/分桶顺序：<strong>{b_summary_str}</strong>。"
      )
    else:
      stacked_banner = (
          f"<strong>Stacked Files:</strong> Merged"
          f" <strong>{len(stacked_parts)} files</strong> vertically, total"
          f" <strong>{len(df_raw)} rows</strong> ({' → '.join(used_sources)});"
          f" Batch Order: <strong>{b_summary_str}</strong>."
      )

  numeric_cols_all = []
  for col in df_raw.columns:
    if col in (
        "Row_Index",
        "File_Row",
        "Source_Batch",
        "_Source_File_",
        "_Batch_ID_",
    ):
      continue
    converted = pd.to_numeric(df_raw[col], errors="coerce")
    non_null = df_raw[col].notna().sum()
    if non_null > 0 and converted.notna().sum() / non_null >= 0.3:
      df_raw[col] = converted
      numeric_cols_all.append(col)

  if not numeric_cols_all:
    st.error("No numeric measurement columns detected.")
    st.stop()

  spec_info = detect_spec_from_columns(df_raw, df_raw.columns)
  measurement_candidates = [
      c for c in numeric_cols_all if c not in spec_info["spec_cols"]
  ] or numeric_cols_all
  _, inferred_groups = infer_parameter_groups(measurement_candidates)

  if st.session_state.get("v1_active_dataset_key") != dataset_key:
    st.session_state["v1_active_dataset_key"] = dataset_key
    st.session_state["v1_project_groups_map"] = {
        k: list(v) for k, v in inferred_groups.items()
    }
    st.session_state["v1_draft_projects"] = []
    st.session_state["v1_confirmed_projects"] = []
    st.session_state["v1_confirmed_groups_snapshot"] = {}
    st.session_state["v1_selection_dirty"] = False
    st.session_state["v1_project_specs_map"] = {}

  proj_map = st.session_state.setdefault(
      "v1_project_groups_map", {k: list(v) for k, v in inferred_groups.items()}
  )
  available_proj_names = list(proj_map.keys())
  draft_default = [
      p
      for p in st.session_state.get("v1_draft_projects", [])
      if p in available_proj_names
  ]

  selected_projects = st.sidebar.multiselect(
      t("proj_sel_v1"),
      options=available_proj_names,
      default=draft_default,
      placeholder="请手动选择需要分析的项目..."
      if lang == "zh"
      else "Select target groups...",
      key=f"v1_ms_draft_projects_{dataset_key}",
  )
  st.session_state["v1_draft_projects"] = selected_projects

  cols_changed_in_expander = False
  with st.sidebar.expander(t("exp_cols"), expanded=False):
    for p_name in available_proj_names:
      updated_cols = st.multiselect(
          f"[{p_name}]",
          options=numeric_cols_all,
          default=[c for c in proj_map[p_name] if c in numeric_cols_all],
          key=f"v1_cols_for_{dataset_key}_{p_name}",
      )
      if updated_cols and updated_cols != proj_map[p_name]:
        proj_map[p_name] = updated_cols
        cols_changed_in_expander = True

    new_grp_name = st.text_input(
        "新增项目组" if lang == "zh" else "New Group Name",
        value="",
        key=f"v1_new_grp_name_{dataset_key}",
    )
    new_grp_cols = st.multiselect(
        "选择通道列" if lang == "zh" else "Select Channels",
        options=numeric_cols_all,
        default=[],
        key=f"v1_new_grp_cols_{dataset_key}",
    )
    if st.button(
        "添加项目组" if lang == "zh" else "Add Group",
        key=f"v1_btn_add_grp_{dataset_key}",
        use_container_width=True,
    ):
      if new_grp_name.strip() and new_grp_cols:
        g_clean = new_grp_name.strip()
        proj_map[g_clean] = list(new_grp_cols)
        if g_clean not in st.session_state["v1_draft_projects"]:
          st.session_state["v1_draft_projects"].append(g_clean)
        st.session_state["v1_selection_dirty"] = True
        st.rerun()

  prev_confirmed = st.session_state.get("v1_confirmed_projects", [])
  prev_snapshot = st.session_state.get("v1_confirmed_groups_snapshot", {})
  current_selected_non_empty = [
      p for p in selected_projects if len(proj_map.get(p, [])) > 0
  ]
  current_snapshot = {
      p: list(proj_map.get(p, [])) for p in current_selected_non_empty
  }
  if (
      current_selected_non_empty != prev_confirmed
      or current_snapshot != prev_snapshot
      or cols_changed_in_expander
  ):
    st.session_state["v1_selection_dirty"] = True

  def compute_recommended_spec(df_src, cols_sel, s_info):
    vals = df_src[list(cols_sel)].to_numpy(dtype=float)
    valid_v = vals[~np.isnan(vals)]
    if len(valid_v) > 0:
      mid = float(np.median(valid_v))
      mad = float(np.median(np.abs(valid_v - mid)))
      robust_std = mad * 1.4826 if mad > 0 else float(np.std(valid_v, ddof=1))
      half_tol = (
          max(round(robust_std * 4.5, 4), 0.2) if robust_std > 0 else 1.0
      )
    else:
      mid, half_tol = 0.0, 1.0
    rec_lsl = (
        s_info["lsl"] if s_info["lsl"] is not None else round(mid - half_tol, 4)
    )
    rec_usl = (
        s_info["usl"] if s_info["usl"] is not None else round(mid + half_tol, 4)
    )
    if s_info["target"] is not None:
      rec_target = s_info["target"]
    elif s_info["lsl"] is not None and s_info["usl"] is not None:
      rec_target = round((s_info["lsl"] + s_info["usl"]) / 2.0, 4)
    else:
      rec_target = round(mid, 4)
    if rec_lsl >= rec_usl:
      rec_lsl, rec_usl = round(mid - 1.0, 4), round(mid + 1.0, 4)
    return float(rec_lsl), float(rec_target), float(rec_usl)

  specs_map = st.session_state.setdefault("v1_project_specs_map", {})
  for p_name in current_selected_non_empty:
    p_key = f"{dataset_key}::{p_name}"
    if p_key not in specs_map:
      rl, rt, ru = compute_recommended_spec(df_raw, proj_map[p_name], spec_info)
      specs_map[p_key] = {"lsl": rl, "target": rt, "usl": ru}

  def _reestimate_all_v1_specs(p_names_list, df_ref, p_map_ref, sp_ref, ds_k):
    for pn in p_names_list:
      pk = f"{ds_k}::{pn}"
      rl, rt, ru = compute_recommended_spec(df_ref, p_map_ref[pn], sp_ref)
      specs_map[pk] = {"lsl": rl, "target": rt, "usl": ru}
      st.session_state[f"v1_spec_lsl_{pk}"] = rl
      st.session_state[f"v1_spec_tgt_{pk}"] = rt
      st.session_state[f"v1_spec_usl_{pk}"] = ru

  generate_clicked = st.sidebar.button(
      t("btn_gen"),
      key=f"v1_btn_gen_charts_{dataset_key}",
      type="primary",
      use_container_width=True,
  )

  st.sidebar.header(t("sec2_v1"))
  flat_spec_values = (
      _render_flat_spec_editor(
          projects_list=current_selected_non_empty,
          dataset_key=dataset_key,
          prefix_tag="v1",
          specs_map=specs_map,
          reest_callback=_reestimate_all_v1_specs,
          reest_args_builder=lambda plist: (
              list(plist),
              df_raw,
              proj_map,
              spec_info,
              dataset_key,
          ),
          lang=lang,
      )
      if current_selected_non_empty
      else {}
  )

  confirmed_base_titles = st.session_state.setdefault(
      "v1_confirmed_base_titles", {}
  )

  def _sync_v1_base_titles(target_list):
    for pn in target_list:
      dk = f"v1_base_title_draft_{pn}"
      if dk in st.session_state:
        val = str(st.session_state[dk]).strip()
        confirmed_base_titles[pn] = val if val else pn
      elif pn not in confirmed_base_titles:
        confirmed_base_titles[pn] = pn

  if generate_clicked:
    st.session_state["v1_confirmed_projects"] = list(current_selected_non_empty)
    st.session_state["v1_confirmed_groups_snapshot"] = {
        p: list(proj_map.get(p, [])) for p in current_selected_non_empty
    }
    st.session_state["v1_selection_dirty"] = False
    _sync_v1_base_titles(current_selected_non_empty)
    for p_name in current_selected_non_empty:
      p_key = f"{dataset_key}::{p_name}"
      if p_name in flat_spec_values:
        cand_l, cand_t, cand_u = flat_spec_values[p_name]
      else:
        cand_l = _safe_float_from_state(
            f"v1_spec_lsl_{p_key}", specs_map[p_key]["lsl"]
        )
        cand_t = _safe_float_from_state(
            f"v1_spec_tgt_{p_key}", specs_map[p_key]["target"]
        )
        cand_u = _safe_float_from_state(
            f"v1_spec_usl_{p_key}", specs_map[p_key]["usl"]
        )
      if cand_l < cand_u:
        specs_map[p_key] = {
            "lsl": float(cand_l),
            "target": float(cand_t),
            "usl": float(cand_u),
        }

  if st.session_state.get("v1_selection_dirty", False):
    render_v1_header(stacked_banner)
    if not current_selected_non_empty:
      render_selection_callout(
          t("pick_proj_prompt_v1"), available_proj_names, lang=lang
      )
    else:
      st.warning(
          f"项目或通道列已变更（已选 {len(current_selected_non_empty)} 项），请点击左侧「{t('btn_gen')}」应用更改。"
          if lang == "zh"
          else f"Selection changed ({len(current_selected_non_empty)} selected). Click '{t('btn_gen')}' on the left to update."
      )
    st.stop()

  confirmed_projects = [
      p
      for p in st.session_state.get("v1_confirmed_projects", [])
      if p in available_proj_names and len(proj_map.get(p, [])) > 0
  ]
  if not confirmed_projects:
    render_v1_header(stacked_banner)
    render_selection_callout(
        t("pick_proj_prompt_v1"), available_proj_names, lang=lang
    )
    st.stop()

  st.sidebar.header(t("sec3_title"))
  first_conf_key = f"{dataset_key}::{confirmed_projects[0]}"
  active_ref_lsl = float(specs_map[first_conf_key]["lsl"])
  active_ref_usl = float(specs_map[first_conf_key]["usl"])

  spike_mode = st.sidebar.selectbox(
      t("spike_label"),
      options=[
          "智能抗差识别（偏离中位数 N 倍 MAD）",
          "按各项目 SPEC 公差倍数识别",
          "自定义单点有效数值区间",
          "不启用单点屏蔽",
      ],
      index=0,
      key=f"v1_spike_mode_{dataset_key}",
  )
  spike_param_val = 15.0
  pt_min_val, pt_max_val = None, None
  if spike_mode == "智能抗差识别（偏离中位数 N 倍 MAD）":
    sp_c1, sp_c2 = st.sidebar.columns([1.15, 1.35])
    spike_param_val = sp_c1.number_input(
        "MAD 倍数",
        min_value=3.0,
        max_value=200.0,
        value=15.0,
        step=1.0,
        key=f"v1_mad_mult_{dataset_key}",
    )
    spike_action = sp_c2.selectbox(
        "异常点处理",
        options=["置空该单元格（保留行内其他列）", "剔除包含异常点的整行"],
        index=0,
        key=f"v1_sp_act_mad_{dataset_key}",
    )
  elif spike_mode == "按各项目 SPEC 公差倍数识别":
    sp_c1, sp_c2 = st.sidebar.columns([1.15, 1.35])
    spike_param_val = sp_c1.number_input(
        "公差倍数",
        min_value=1.0,
        max_value=50.0,
        value=3.0,
        step=0.5,
        key=f"v1_tol_mult_{dataset_key}",
    )
    spike_action = sp_c2.selectbox(
        "异常点处理",
        options=["置空该单元格（保留行内其他列）", "剔除包含异常点的整行"],
        index=0,
        key=f"v1_sp_act_tol_{dataset_key}",
    )
  elif spike_mode == "自定义单点有效数值区间":
    sp_c1, sp_c2 = st.sidebar.columns(2)
    pt_min_val = sp_c1.number_input(
        "单点最小值",
        value=float(active_ref_lsl - (active_ref_usl - active_ref_lsl)),
        format="%.4f",
        key=f"v1_pt_min_{dataset_key}",
    )
    pt_max_val = sp_c2.number_input(
        "单点最大值",
        value=float(active_ref_usl + (active_ref_usl - active_ref_lsl)),
        format="%.4f",
        key=f"v1_pt_max_{dataset_key}",
    )
    spike_action = sp_c2.selectbox(
        "异常点处理",
        options=["置空该单元格（保留行内其他列）", "剔除包含异常点的整行"],
        index=0,
        key=f"v1_sp_act_rng_{dataset_key}",
    )
  else:
    spike_action = "置空该单元格（保留行内其他列）"

  exclude_ranges_str = st.sidebar.text_input(
      t("excl_rows"),
      value="",
      placeholder="1-250, 600-630",
      key=f"v1_excl_rows_{dataset_key}",
  )
  filter_mode = st.sidebar.selectbox(
      t("filter_label"),
      options=[
          "不屏蔽（保留全部行）",
          "按各项目 SPEC 范围过滤",
          "按自定义范围过滤（超出设定区间屏蔽）",
      ],
      index=0,
      key=f"v1_filter_mode_{dataset_key}",
  )
  custom_min, custom_max = None, None
  if filter_mode == "按自定义范围过滤（超出设定区间屏蔽）":
    c_min, c_max = st.sidebar.columns(2)
    custom_min = c_min.number_input(
        "允许最小值",
        value=float(active_ref_lsl),
        format="%.4f",
        key=f"v1_c_min_{dataset_key}",
    )
    custom_max = c_max.number_input(
        "允许最大值",
        value=float(active_ref_usl),
        format="%.4f",
        key=f"v1_c_max_{dataset_key}",
    )
    if custom_min >= custom_max:
      st.sidebar.error("Min must be less than Max.")
      st.stop()

  st.sidebar.markdown("---")
  with st.sidebar.expander(
      "西格玛 / CPK 波动校准" if lang == "zh" else "Sigma / CPK Tuning",
      expanded=False,
  ):
    sigma_target_proj = st.selectbox(
        "校准作用项目" if lang == "zh" else "Target Group",
        options=["全部已选项目"] + confirmed_projects,
        index=0,
        key=f"v1_sig_proj_{dataset_key}",
    )
    enable_sigma_tuning = st.checkbox(
        "启用西格玛校准" if lang == "zh" else "Enable Sigma Tuning",
        value=False,
        key=f"v1_en_sig_{dataset_key}",
    )
    tuning_mode = st.radio(
        "校准方式" if lang == "zh" else "Mode",
        options=["直接指定目标西格玛 (σ)", "按目标 CPK 自动推算西格玛"],
        index=0,
        key=f"v1_tun_mode_{dataset_key}",
    )
    center_align_pct = st.slider(
        "均值向 Target 居中比例 (%)" if lang == "zh" else "Centering (%)",
        min_value=0,
        max_value=100,
        value=0,
        step=5,
        key=f"v1_ctr_pct_{dataset_key}",
    )
    if tuning_mode == "直接指定目标西格玛 (σ)":
      manual_target_sigma = st.number_input(
          "目标组内西格玛 (Target Within σ)",
          min_value=0.000001,
          value=0.020000,
          format="%.6f",
          key=f"v1_man_sig_{dataset_key}",
      )
      target_cpk_goal = 1.33
    else:
      manual_target_sigma = None
      target_cpk_goal = st.selectbox(
          "目标 CPK 标准",
          options=[1.33, 1.50, 1.67, 2.00],
          index=0,
          key=f"v1_tgt_cpk_{dataset_key}",
      )

  project_bundles = {}
  for p_name in confirmed_projects:
    pk = f"{dataset_key}::{p_name}"
    sp = specs_map[pk]
    if sp["lsl"] >= sp["usl"]:
      continue
    apply_tun_p = enable_sigma_tuning and (
        sigma_target_proj == "全部已选项目" or sigma_target_proj == p_name
    )
    b_data = cached_build_v1_bundle(
        df_raw,
        tuple(proj_map[p_name]),
        sp["lsl"],
        sp["target"],
        sp["usl"],
        spike_mode,
        float(spike_param_val),
        spike_action,
        pt_min_val,
        pt_max_val,
        exclude_ranges_str,
        filter_mode,
        custom_min,
        custom_max,
        apply_tun_p,
        int(center_align_pct),
        tuning_mode,
        manual_target_sigma,
        float(target_cpk_goal),
    )
    if b_data is not None:
      b_data["fp"] = _bundle_fingerprint(b_data)
      project_bundles[p_name] = b_data

  if not project_bundles:
    st.error("Insufficient valid data points under current filter settings.")
    st.stop()

  ready_projects = list(project_bundles.keys())
  render_v1_header(stacked_banner)

  top_title_col, top_border_col = st.columns([4.4, 1.0])
  with top_title_col:
    _render_flat_group_names_panel(
        ready_projects=ready_projects,
        confirmed_dict=confirmed_base_titles,
        sync_callback=_sync_v1_base_titles,
        btn_key="v1_base_title",
        dataset_key=dataset_key,
        lang=lang,
    )
  with top_border_col:
    show_outer_border = st.checkbox(
        t("border_chk"), value=True, key=f"v1_show_border_{dataset_key}"
    )

  for p_name in ready_projects:
    if p_name not in confirmed_base_titles:
      dk = f"v1_base_title_draft_{p_name}"
      val = str(st.session_state.get(dk, "")).strip()
      confirmed_base_titles[p_name] = val if val else p_name

  def get_project_titles(p_name):
    base_n = str(confirmed_base_titles.get(p_name, p_name)).strip() or p_name
    return _build_v1_titles_from_base(base_n, lang=lang)

  ASPECT_OPTIONS = ["4 : 3", "3 : 2", "16 : 9", "2.2 : 1", "Custom"]

  def render_aspect_selector(container_col, key_prefix, default_idx=0):
    preset = container_col.selectbox(
        "比例 / Aspect",
        options=ASPECT_OPTIONS,
        index=default_idx,
        key=f"v1_{key_prefix}_{dataset_key}_aspect_preset",
    )
    if preset == "4 : 3":
      fw, fh = 9.6, 7.2
    elif preset == "3 : 2":
      fw, fh = 10.5, 7.0
    elif preset == "16 : 9":
      fw, fh = 12.8, 7.2
    elif preset == "2.2 : 1":
      fw, fh = 13.6, 6.2
    else:
      sub_c1, sub_c2 = container_col.columns(2)
      rw = sub_c1.number_input(
          "W",
          min_value=1.0,
          max_value=30.0,
          value=4.0,
          step=0.5,
          key=f"v1_{key_prefix}_{dataset_key}_rw",
      )
      rh = sub_c2.number_input(
          "H",
          min_value=1.0,
          max_value=30.0,
          value=3.0,
          step=0.5,
          key=f"v1_{key_prefix}_{dataset_key}_rh",
      )
      fh = 7.0
      fw = float(np.clip(fh * (rw / max(rh, 1e-6)), 6.5, 16.0))
    px_cap = 1800 if active_dpi >= DPI_HD else 1600
    px_w = int(min(px_cap, max(680, fw * 110)))
    return fw, fh, px_w

  summary_rows = []
  for p_name in ready_projects:
    b = project_bundles[p_name]
    summary_rows.append({
        "Group" if lang == "en" else "项目组": p_name,
        "Channels" if lang == "en" else "通道数": len(b["cols"]),
        "Valid Rows" if lang == "en" else "有效行数": len(b["df_clean"]),
        "Sample N" if lang == "en" else "总样本 N": b["total_n"],
        "Masked Pts" if lang == "en" else "屏蔽单点": b["masked_cells"],
        "LSL": b["lsl"],
        "Target": b["target"],
        "USL": b["usl"],
        "Mean" if lang == "en" else "均值": round(b["sample_mean"], 4),
        "StDev(Wi)" if lang == "en" else "组内σ": round(b["std_within"], 5),
        "CPK": round(b["cpk"], 2) if np.isfinite(b["cpk"]) else None,
        "PPK": round(b["ppk"], 2) if np.isfinite(b["ppk"]) else None,
    })
  st.dataframe(pd.DataFrame(summary_rows), width="stretch", hide_index=True)

  v1_color_by_batch = batch_cfg_v1["color_by_batch"]
  v1_show_batch_markers = batch_cfg_v1["show_batch_markers"]
  v1_show_date_groups = batch_cfg_v1["show_date_groups"]
  v1_keep_lines = batch_cfg_v1["show_all_boundary_lines"]
  v1_shorten = batch_cfg_v1["shorten_labels"]
  v1_px_gap = batch_cfg_v1["min_px_gap"]
  v1_stagger = batch_cfg_v1["stagger_levels"]
  v1_leg_pos = batch_cfg_v1["legend_position"]

  if len(ready_projects) > 1:
    zip_state_key = f"v1_zip_bytes_{dataset_key}"
    zip_sig_key = f"v1_zip_sig_{dataset_key}"
    cur_zip_sig = (
        "|".join(
            f"{pn}:{project_bundles[pn]['fp']}:{confirmed_base_titles.get(pn, pn)}"
            for pn in ready_projects
        )
        + f"|dpi={active_dpi}|border={show_outer_border}|lang={lang}|cbb={v1_color_by_batch}|sbm={v1_show_batch_markers}"
        + f"|sdg={v1_show_date_groups}|kl={v1_keep_lines}|sh={v1_shorten}|gap={v1_px_gap}|stg={v1_stagger}|lp={v1_leg_pos}"
    )
    if st.button(t("zip_btn_v1"), key=f"v1_prep_zip_{dataset_key}"):
      zip_buf = io.BytesIO()
      with zipfile.ZipFile(
          zip_buf, "w", compression=zipfile.ZIP_DEFLATED
      ) as zf:
        for p_name in ready_projects:
          b = project_bundles[p_name]
          t_cap, t_box, t_ts, t_sc, t_mean = get_project_titles(p_name)
          safe_p = re.sub(r'[\\/*?:"<>|]', "_", p_name)
          zf.writestr(
              f"{safe_p}/{safe_p}_CPK.png",
              cached_capability_png(
                  b["fp"],
                  b,
                  t_cap,
                  9.6,
                  7.2,
                  show_outer_border,
                  dpi_val=active_dpi,
              ),
          )
          zf.writestr(
              f"{safe_p}/{safe_p}_BoxPlot.png",
              cached_box_png(
                  b["fp"],
                  b,
                  t_box,
                  9.6,
                  7.2,
                  False,
                  False,
                  False,
                  4,
                  show_outer_border,
                  dpi_val=active_dpi,
              ),
          )
          zf.writestr(
              f"{safe_p}/{safe_p}_TimeSeries.png",
              cached_time_series_png(
                  b["fp"],
                  b,
                  t_ts,
                  13.6,
                  6.2,
                  "Sequence (1..N)",
                  "Auto",
                  None,
                  None,
                  show_outer_border,
                  v1_color_by_batch,
                  v1_show_batch_markers,
                  v1_keep_lines,
                  v1_shorten,
                  v1_px_gap,
                  v1_stagger,
                  v1_leg_pos,
                  v1_show_date_groups,
                  dpi_val=active_dpi,
              ),
          )
          zf.writestr(
              f"{safe_p}/{safe_p}_ScatterSeries.png",
              cached_scatter_series_png(
                  b["fp"],
                  b,
                  t_sc,
                  13.6,
                  6.2,
                  "Sequence (1..N)",
                  "Auto",
                  None,
                  None,
                  None,
                  show_outer_border,
                  v1_color_by_batch,
                  v1_show_batch_markers,
                  v1_keep_lines,
                  v1_shorten,
                  v1_px_gap,
                  v1_stagger,
                  v1_leg_pos,
                  v1_show_date_groups,
                  dpi_val=active_dpi,
              ),
          )
          zf.writestr(
              f"{safe_p}/{safe_p}_RowMean_Trend.png",
              cached_row_mean_png(
                  b["fp"],
                  b,
                  t_mean,
                  13.6,
                  6.2,
                  "Sequence (1..N)",
                  "Auto",
                  None,
                  None,
                  show_outer_border,
                  lang=lang,
                  color_by_batch=v1_color_by_batch,
                  show_batch_markers=v1_show_batch_markers,
                  show_all_boundary_lines=v1_keep_lines,
                  shorten_labels=v1_shorten,
                  min_px_gap=v1_px_gap,
                  stagger_levels=v1_stagger,
                  show_date_groups=v1_show_date_groups,
                  dpi_val=active_dpi,
              ),
          )
      st.session_state[zip_state_key] = zip_buf.getvalue()
      st.session_state[zip_sig_key] = cur_zip_sig

    if (
        st.session_state.get(zip_state_key)
        and st.session_state.get(zip_sig_key) == cur_zip_sig
    ):
      safe_sheet = re.sub(r'[\\/*?:"<>|]', "_", str(selected_sheet))
      st.download_button(
          t("zip_dl"),
          data=st.session_state[zip_state_key],
          file_name=f"{safe_sheet}_SPC_Charts_{active_dpi}dpi.zip",
          mime="application/zip",
          key=f"v1_dl_zip_{dataset_key}",
      )

  proj_tabs = st.tabs([f"{p_name}" for p_name in ready_projects])
  for p_tab, p_name in zip(proj_tabs, ready_projects):
    with p_tab:
      b = project_bundles[p_name]
      bfp = b["fp"]
      t_cap, t_box, t_ts, t_sc, t_mean = get_project_titles(p_name)
      safe_prefix = re.sub(r'[\\/*?:"<>|]', "_", p_name)
      all_v = b["all_valid_vals"]
      p_lsl, p_usl = b["lsl"], b["usl"]

      tab_cap, tab_box, tab_ts, tab_sc, tab_mean, tab_data = st.tabs([
          t("tab_cap"),
          t("tab_box"),
          t("tab_ts"),
          t("tab_sc"),
          t("tab_mean"),
          t("tab_data"),
      ])

      with tab_cap:
        cc1, cc2, cc3, cc4, _ = st.columns([1.4, 1.0, 1.0, 1.0, 1.6])
        cap_w, cap_h, cap_px = render_aspect_selector(
            cc1, f"cap_{p_name}", default_idx=0
        )
        cap_x_mode = cc2.selectbox(
            "X-Axis",
            options=["Auto", "Manual"],
            index=0,
            key=f"v1_cap_x_{dataset_key}_{p_name}",
        )
        d_xmin, d_xmax = float(np.min(all_v)), float(np.max(all_v))
        cap_xmin, cap_xmax = None, None
        if cap_x_mode == "Manual":
          cap_xmin = cc3.number_input(
              "X-Min",
              value=round(max(d_xmin, p_lsl - 0.15 * (p_usl - p_lsl)), 4),
              format="%.4f",
              key=f"v1_cap_xmin_{dataset_key}_{p_name}",
          )
          cap_xmax = cc4.number_input(
              "X-Max",
              value=round(min(d_xmax, p_usl + 0.15 * (p_usl - p_lsl)), 4),
              format="%.4f",
              key=f"v1_cap_xmax_{dataset_key}_{p_name}",
          )
        png_cap = cached_capability_png(
            bfp,
            b,
            t_cap,
            cap_w,
            cap_h,
            show_outer_border,
            cap_x_mode,
            cap_xmin,
            cap_xmax,
            dpi_val=active_dpi,
        )
        st.image(png_cap, width=cap_px)
        render_chart_action_bar(
            png_cap,
            f"{safe_prefix}_CPK_{active_dpi}dpi.png",
            f"v1_cap_{dataset_key}_{p_name}",
        )

      with tab_box:
        bc1, bc2, bc3, bc4, bc5 = st.columns([1.2, 1.2, 1.3, 0.9, 1.6])
        show_box_median = bc1.checkbox(
            "Median", value=False, key=f"v1_bmed_{dataset_key}_{p_name}"
        )
        show_box_mean = bc2.checkbox(
            "Mean", value=False, key=f"v1_bmean_{dataset_key}_{p_name}"
        )
        show_box_outliers = bc3.checkbox(
            "Outliers", value=False, key=f"v1_bout_{dataset_key}_{p_name}"
        )
        box_decimals = bc4.selectbox(
            "Decimals",
            options=[2, 3, 4, 5, 6],
            index=2,
            key=f"v1_bdec_{dataset_key}_{p_name}",
        )
        box_w, box_h, box_px = render_aspect_selector(
            bc5, f"box_{p_name}", default_idx=0
        )
        png_box = cached_box_png(
            bfp,
            b,
            t_box,
            box_w,
            box_h,
            show_box_outliers,
            show_box_median,
            show_box_mean,
            box_decimals,
            show_outer_border,
            dpi_val=active_dpi,
        )
        st.image(png_box, width=box_px)
        render_chart_action_bar(
            png_box,
            f"{safe_prefix}_BoxPlot_{active_dpi}dpi.png",
            f"v1_box_{dataset_key}_{p_name}",
        )

      with tab_ts:
        tc1, tc2, tc3, tc4, tc5 = st.columns([1.6, 1.4, 0.9, 0.9, 1.5])
        ts_x_mode = tc1.selectbox(
            "X-Axis",
            options=["Sequence (1..N)", "Row Index"],
            index=0,
            key=f"v1_ts_x_{dataset_key}_{p_name}",
        )
        ts_y_mode = tc2.selectbox(
            "Y-Axis",
            options=["Auto", "Manual"],
            index=0,
            key=f"v1_ts_y_{dataset_key}_{p_name}",
        )
        d_ymin, d_ymax = float(np.min(all_v)), float(np.max(all_v))
        pad = max((d_ymax - d_ymin) * 0.1, 0.02)
        ts_ymin, ts_ymax = None, None
        if ts_y_mode == "Manual":
          ts_ymin = tc3.number_input(
              "Y-Min",
              value=round(d_ymin - pad, 4),
              format="%.4f",
              key=f"v1_ts_ymin_{dataset_key}_{p_name}",
          )
          ts_ymax = tc4.number_input(
              "Y-Max",
              value=round(d_ymax + pad, 4),
              format="%.4f",
              key=f"v1_ts_ymax_{dataset_key}_{p_name}",
          )
        ts_w, ts_h, ts_px = render_aspect_selector(
            tc5, f"ts_{p_name}", default_idx=3
        )
        png_ts = cached_time_series_png(
            bfp,
            b,
            t_ts,
            ts_w,
            ts_h,
            ts_x_mode,
            ts_y_mode,
            ts_ymin,
            ts_ymax,
            show_outer_border,
            v1_color_by_batch,
            v1_show_batch_markers,
            v1_keep_lines,
            v1_shorten,
            v1_px_gap,
            v1_stagger,
            v1_leg_pos,
            v1_show_date_groups,
            dpi_val=active_dpi,
        )
        st.image(png_ts, width=ts_px)
        render_chart_action_bar(
            png_ts,
            f"{safe_prefix}_TimeSeries_{active_dpi}dpi.png",
            f"v1_ts_{dataset_key}_{p_name}",
        )

      with tab_sc:
        sc1, sc2, sc3, sc4, sc5, sc6 = st.columns(
            [1.5, 1.3, 0.85, 0.85, 0.9, 1.4]
        )
        sc_x_mode = sc1.selectbox(
            "X-Axis",
            options=["Sequence (1..N)", "Row Index"],
            index=0,
            key=f"v1_sc_x_{dataset_key}_{p_name}",
        )
        sc_y_mode = sc2.selectbox(
            "Y-Axis",
            options=["Auto", "Manual"],
            index=0,
            key=f"v1_sc_y_{dataset_key}_{p_name}",
        )
        d_ymin, d_ymax = float(np.min(all_v)), float(np.max(all_v))
        pad = max((d_ymax - d_ymin) * 0.1, 0.02)
        sc_ymin, sc_ymax = None, None
        if sc_y_mode == "Manual":
          sc_ymin = sc3.number_input(
              "Y-Min",
              value=round(d_ymin - pad, 4),
              format="%.4f",
              key=f"v1_sc_ymin_{dataset_key}_{p_name}",
          )
          sc_ymax = sc4.number_input(
              "Y-Max",
              value=round(d_ymax + pad, 4),
              format="%.4f",
              key=f"v1_sc_ymax_{dataset_key}_{p_name}",
          )
        sc_pt_size = sc5.number_input(
            "Size",
            min_value=1.0,
            max_value=40.0,
            value=6.0 if len(all_v) > 3000 else 10.0,
            step=1.0,
            key=f"v1_sc_pt_{dataset_key}_{p_name}",
        )
        sc_w, sc_h, sc_px = render_aspect_selector(
            sc6, f"sc_{p_name}", default_idx=3
        )
        png_sc = cached_scatter_series_png(
            bfp,
            b,
            t_sc,
            sc_w,
            sc_h,
            sc_x_mode,
            sc_y_mode,
            sc_ymin,
            sc_ymax,
            sc_pt_size,
            show_outer_border,
            v1_color_by_batch,
            v1_show_batch_markers,
            v1_keep_lines,
            v1_shorten,
            v1_px_gap,
            v1_stagger,
            v1_leg_pos,
            v1_show_date_groups,
            dpi_val=active_dpi,
        )
        st.image(png_sc, width=sc_px)
        render_chart_action_bar(
            png_sc,
            f"{safe_prefix}_ScatterSeries_{active_dpi}dpi.png",
            f"v1_sc_{dataset_key}_{p_name}",
        )

      with tab_mean:
        mc1, mc2, mc3, mc4, mc5 = st.columns([1.6, 1.4, 0.9, 0.9, 1.5])
        mean_x_mode = mc1.selectbox(
            "X-Axis",
            options=["Sequence (1..N)", "Row Index"],
            index=0,
            key=f"v1_mean_x_{dataset_key}_{p_name}",
        )
        mean_y_mode = mc2.selectbox(
            "Y-Axis",
            options=["Auto", "Manual"],
            index=0,
            key=f"v1_mean_y_{dataset_key}_{p_name}",
        )
        mean_ymin, mean_ymax = None, None
        if mean_y_mode == "Manual":
          spec_span = p_usl - p_lsl
          mean_ymin = mc3.number_input(
              "Y-Min",
              value=round(p_lsl - 0.5 * spec_span, 4),
              format="%.4f",
              key=f"v1_mean_ymin_{dataset_key}_{p_name}",
          )
          mean_ymax = mc4.number_input(
              "Y-Max",
              value=round(p_usl + 0.25 * spec_span, 4),
              format="%.4f",
              key=f"v1_mean_ymax_{dataset_key}_{p_name}",
          )
        mean_w, mean_h, mean_px = render_aspect_selector(
            mc5, f"mean_{p_name}", default_idx=3
        )
        png_mean = cached_row_mean_png(
            bfp,
            b,
            t_mean,
            mean_w,
            mean_h,
            mean_x_mode,
            mean_y_mode,
            mean_ymin,
            mean_ymax,
            show_outer_border,
            lang=lang,
            color_by_batch=v1_color_by_batch,
            show_batch_markers=v1_show_batch_markers,
            show_all_boundary_lines=v1_keep_lines,
            shorten_labels=v1_shorten,
            min_px_gap=v1_px_gap,
            stagger_levels=v1_stagger,
            show_date_groups=v1_show_date_groups,
            dpi_val=active_dpi,
        )
        st.image(png_mean, width=mean_px)
        render_chart_action_bar(
            png_mean,
            f"{safe_prefix}_RowMean_Trend_{active_dpi}dpi.png",
            f"v1_mean_{dataset_key}_{p_name}",
        )

      with tab_data:
        load_v1_data = st.checkbox(
            t("load_data_chk"),
            value=False,
            key=f"v1_load_data_{dataset_key}_{p_name}",
        )
        if load_v1_data:
          df_clean_export = b["df_clean"].drop(
              columns=["_Row_Mean_"], errors="ignore"
          )
          df_removed_export = b["df_removed"].drop(
              columns=["_Row_Mean_"], errors="ignore"
          )
          excel_buf = io.BytesIO()
          with pd.ExcelWriter(excel_buf, engine="openpyxl") as writer:
            df_clean_export.to_excel(
                writer, sheet_name="Valid_Data", index=False
            )
            df_removed_export.to_excel(
                writer, sheet_name="Filtered_Out_Rows", index=False
            )
          excel_buf.seek(0)
          st.download_button(
              t("dl_btn"),
              data=excel_buf,
              file_name=f"{safe_prefix}_Filtered.xlsx",
              mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
              key=f"v1_dl_xlsx_{dataset_key}_{p_name}",
          )
          sub_t1, sub_t2 = st.tabs(["Valid Data", "Filtered Out Rows"])
          with sub_t1:
            st.dataframe(df_clean_export, width="stretch")
          with sub_t2:
            st.dataframe(df_removed_export, width="stretch")
        else:
          st.info(
              f"当前已跳过表格渲染与 Excel 打包（有效数据 **{len(b['df_clean'])}** 行，已过滤 **{len(b['df_removed'])}** 行）。勾选上方复选框即可查看明细或导出 `.xlsx`。"
              if lang == "zh"
              else f"Detail table rendering & Excel export skipped (**{len(b['df_clean'])}** valid rows, **{len(b['df_removed'])}** filtered rows)."
          )


# ==============================================================================
#                    版本 2.0：多批次对比分析
# ==============================================================================
@st.cache_data(show_spinner=False)
def _v2_prepare_clean_raw_df(raw_sheet_df):
  df_w = raw_sheet_df.dropna(how="all").reset_index(drop=True).copy()
  if df_w.empty:
    return None, []
  df_w.insert(0, "Row_Index", np.arange(1, len(df_w) + 1))
  num_cols = []
  for col in df_w.columns:
    if col == "Row_Index":
      continue
    converted = pd.to_numeric(df_w[col], errors="coerce")
    non_null = df_w[col].notna().sum()
    if non_null > 0 and converted.notna().sum() / non_null >= 0.3:
      df_w[col] = converted
      num_cols.append(col)
  return df_w, num_cols


def _v2_compute_recommended_spec_multi(b_list, cols_sel, s_info):
  all_pieces = []
  for b in b_list:
    valid_cols = [c for c in cols_sel if c in b["df_raw"].columns]
    if valid_cols:
      arr = b["df_raw"][valid_cols].to_numpy(dtype=float)
      vv = arr[~np.isnan(arr)]
      if len(vv) > 0:
        all_pieces.append(vv)

  if all_pieces:
    valid_v = np.concatenate(all_pieces)
    mid = float(np.median(valid_v))
    mad = float(np.median(np.abs(valid_v - mid)))
    robust_std = mad * 1.4826 if mad > 0 else float(np.std(valid_v, ddof=1))
    half_tol = max(round(robust_std * 4.5, 4), 0.2) if robust_std > 0 else 1.0
  else:
    mid, half_tol = 0.0, 1.0

  rec_lsl = (
      s_info["lsl"] if s_info["lsl"] is not None else round(mid - half_tol, 4)
  )
  rec_usl = (
      s_info["usl"] if s_info["usl"] is not None else round(mid + half_tol, 4)
  )
  if s_info["target"] is not None:
    rec_target = s_info["target"]
  elif s_info["lsl"] is not None and s_info["usl"] is not None:
    rec_target = round((s_info["lsl"] + s_info["usl"]) / 2.0, 4)
  else:
    rec_target = round(mid, 4)
  if rec_lsl >= rec_usl:
    rec_lsl, rec_usl = round(mid - 1.0, 4), round(mid + 1.0, 4)
  return float(rec_lsl), float(rec_target), float(rec_usl)


def _v2_build_project_bundles(
    batch_entries,
    confirmed_projects,
    proj_map,
    specs_map,
    dataset_key,
    spike_mode,
    spike_param_val,
    spike_action,
    pt_min_val,
    pt_max_val,
    exclude_ranges_str,
    filter_mode,
    custom_min,
    custom_max,
    sample_range_mode,
    custom_seq_start,
    custom_seq_end,
    enable_sigma_tuning,
    sigma_target_proj,
    sigma_target_batch,
    center_align_pct,
    tuning_mode,
    manual_target_sigma,
    target_cpk_goal,
):
  bundles_by_project = {}
  for p_name in confirmed_projects:
    pk = f"{dataset_key}::{p_name}"
    sp = specs_map[pk]
    if sp["lsl"] >= sp["usl"]:
      continue

    stage1_map = {}
    for b_entry in batch_entries:
      pre = cached_prefilter_v2_batch(
          b_entry["df_raw"],
          b_entry["label"],
          tuple(proj_map[p_name]),
          sp["lsl"],
          sp["target"],
          sp["usl"],
          spike_mode,
          float(spike_param_val),
          spike_action,
          pt_min_val,
          pt_max_val,
          exclude_ranges_str,
          filter_mode,
          custom_min,
          custom_max,
      )
      if pre is not None:
        stage1_map[b_entry["label"]] = pre

    if not stage1_map:
      continue

    min_valid_len = min(len(v["df_clean"]) for v in stage1_map.values())
    p_batch_map = {}
    for b_lbl, pre in stage1_map.items():
      df_c_sub = pre["df_clean"].copy()
      n_cur = len(df_c_sub)
      if sample_range_mode == "对齐最短批次样本数（截断到 Min N）":
        keep_mask = np.arange(n_cur) < min_valid_len
      elif sample_range_mode == "自定义有效样本序号区间 (Start..End)":
        seq_1based = np.arange(1, n_cur + 1)
        keep_mask = (seq_1based >= custom_seq_start) & (
            seq_1based <= custom_seq_end
        )
      else:
        keep_mask = np.ones(n_cur, dtype=bool)

      df_c_final = df_c_sub[keep_mask].copy().reset_index(drop=True)
      df_r_extra = df_c_sub[~keep_mask].drop(
          columns=["_Row_Mean_"], errors="ignore"
      )
      df_r_final = pd.concat([pre["df_removed"], df_r_extra], ignore_index=True)

      proj_match = (
          sigma_target_proj == "全部已选项目" or sigma_target_proj == p_name
      )
      batch_match = (sigma_target_batch == "全部对比批次") or (
          sigma_target_batch == b_lbl
      )
      apply_tun_b = bool(enable_sigma_tuning and proj_match and batch_match)

      b_obj = _compute_spc_metrics_from_clean(
          df_c_final,
          df_r_final,
          pre["masked_cells"],
          pre["valid_cols"],
          sp["lsl"],
          sp["target"],
          sp["usl"],
          apply_tun_b,
          int(center_align_pct),
          tuning_mode,
          manual_target_sigma,
          float(target_cpk_goal),
          extra_meta={"batch_label": b_lbl},
      )
      if b_obj is not None:
        b_obj["fp"] = _bundle_fingerprint(b_obj)
        p_batch_map[b_lbl] = b_obj

    if p_batch_map:
      bundles_by_project[p_name] = p_batch_map

  return bundles_by_project


def run_v2_app():
  render_sidebar_mode_switcher("v2")
  lang = st.session_state.get("ui_lang", "zh")
  active_dpi = get_active_dpi()

  def render_v2_header():
    st.markdown(
        f"<span style='border:1px solid rgba(148,163,184,0.4);"
        f"background:rgba(148,163,184,0.12);font-size:11px;font-weight:600;"
        f"padding:2px 10px;border-radius:999px;'>{t('v2_badge')}</span>",
        unsafe_allow_html=True,
    )
    st.title(t("app_title"))
    st.caption(f"Created by xu · {active_dpi} DPI")

  st.sidebar.header(t("sec1_v2"))
  uploaded_files = st.sidebar.file_uploader(
      t("up_v2"),
      type=["xlsx", "xls", "csv"],
      accept_multiple_files=True,
      key="v2_uploader",
  )

  if not uploaded_files or len(uploaded_files) < 2:
    render_v2_header()
    if not uploaded_files:
      st.info(t("hint_v2_empty"))
    else:
      st.warning(t("hint_v2_one"))
    st.stop()

  raw_file_items = []
  for f_idx, up_file in enumerate(uploaded_files):
    try:
      s_dict = load_workbook_sheets(up_file.getvalue(), up_file.name)
    except Exception as exc:
      st.error(f"[{up_file.name}] Error: {exc}")
      st.stop()
    sheet_names = list(s_dict.keys())
    chosen_sheet = st.sidebar.selectbox(
        f"Batch {f_idx + 1} Sheet ({up_file.name})",
        options=sheet_names,
        index=0,
        key=f"v2_sheet_{f_idx}_{up_file.name}",
    )
    df_clean_raw, num_cols = _v2_prepare_clean_raw_df(s_dict[chosen_sheet])
    if df_clean_raw is None or not num_cols:
      st.error(f"[{up_file.name} - {chosen_sheet}] No numeric columns found.")
      st.stop()
    df_clean_raw["_Source_File_"] = up_file.name
    raw_file_items.append({
        "idx": f_idx,
        "file_name": up_file.name,
        "sheet": chosen_sheet,
        "df_raw": df_clean_raw,
        "numeric_cols": num_cols,
        "spec_info": detect_spec_from_columns(
            df_clean_raw, df_clean_raw.columns
        ),
    })

  source_items_v2 = [
      {"id": it["file_name"], "display": it["file_name"]}
      for it in raw_file_items
  ]
  v2_dataset_pre_key = "||".join(
      f"{it['file_name']}::{it['sheet']}" for it in raw_file_items
  )
  batch_cfg_v2 = _render_batch_identification_controls(
      prefix_key=f"v2_bcfg_{v2_dataset_pre_key}",
      df_sample=raw_file_items[0]["df_raw"],
      source_items=source_items_v2,
      lang=lang,
      allow_mode=True,
  )

  batch_entries = []
  if batch_cfg_v2["mode_choice"] == "manual" and batch_cfg_v2[
      "manual_logic"
  ] in ("by_time_range", "by_time_bucket"):
    merged_for_time = pd.concat(
        [it["df_raw"] for it in raw_file_items], ignore_index=True
    ).reset_index(drop=True)
    merged_for_time["Row_Index"] = np.arange(1, len(merged_for_time) + 1)
    assigned_df = _assign_batches_to_df(
        merged_for_time,
        mode_choice="manual",
        manual_logic_choice=batch_cfg_v2["manual_logic"],
        time_col=batch_cfg_v2["time_col"],
        time_ranges_cfg=batch_cfg_v2["time_ranges_cfg"],
        default_fallback_label="Time_Batch_1",
        bucket_mode=batch_cfg_v2["bucket_mode"],
        shift_start_hour=batch_cfg_v2["shift_start_hour"],
        bucket_row_step=batch_cfg_v2["bucket_row_step"],
    )
    unique_t_batches = list(dict.fromkeys(assigned_df["_Batch_ID_"].astype(str)))
    for t_idx, b_lbl in enumerate(unique_t_batches):
      sub_df = (
          assigned_df[assigned_df["_Batch_ID_"] == b_lbl]
          .copy()
          .reset_index(drop=True)
      )
      sub_df["Row_Index"] = np.arange(1, len(sub_df) + 1)
      batch_entries.append({
          "idx": t_idx,
          "file_name": b_lbl,
          "sheet": raw_file_items[0]["sheet"],
          "label": b_lbl,
          "df_raw": sub_df,
          "numeric_cols": raw_file_items[0]["numeric_cols"],
          "spec_info": raw_file_items[0]["spec_info"],
      })
  else:
    grouped_slices = {}
    grouped_order = []
    for f_idx, it in enumerate(raw_file_items):
      if batch_cfg_v2["mode_choice"] == "auto_filename":
        lbl = extract_batch_from_filename(it["file_name"])[0]
      else:
        custom_n = batch_cfg_v2["file_custom_names"].get(
            it["file_name"], os.path.splitext(it["file_name"])[0]
        )
        prefix_b = "批次" if lang == "zh" else "Batch "
        lbl = f"{prefix_b}{f_idx + 1}: {custom_n}"
      if lbl not in grouped_slices:
        grouped_slices[lbl] = []
        grouped_order.append(lbl)
      grouped_slices[lbl].append(it)

    for b_idx, lbl in enumerate(grouped_order):
      items_in_b = grouped_slices[lbl]
      if len(items_in_b) == 1:
        base_it = items_in_b[0]
        df_b = base_it["df_raw"].copy().reset_index(drop=True)
        df_b["Row_Index"] = np.arange(1, len(df_b) + 1)
        batch_entries.append({
            "idx": b_idx,
            "file_name": base_it["file_name"],
            "sheet": base_it["sheet"],
            "label": lbl,
            "df_raw": df_b,
            "numeric_cols": base_it["numeric_cols"],
            "spec_info": base_it["spec_info"],
        })
      else:
        df_b = pd.concat(
            [x["df_raw"] for x in items_in_b], ignore_index=True
        ).reset_index(drop=True)
        df_b["Row_Index"] = np.arange(1, len(df_b) + 1)
        batch_entries.append({
            "idx": b_idx,
            "file_name": "+".join(x["file_name"] for x in items_in_b),
            "sheet": items_in_b[0]["sheet"],
            "label": lbl,
            "df_raw": df_b,
            "numeric_cols": items_in_b[0]["numeric_cols"],
            "spec_info": items_in_b[0]["spec_info"],
        })

  if len(batch_entries) < 2:
    st.warning(
        "当前批次划分后仅有 1 个批次，请调整时间粒度/范围或文件批次设置以生成至少 2 个批次进行对比。"
        if lang == "zh"
        else "Only 1 batch formed after grouping; adjust time buckets/ranges or batch names."
    )
    st.stop()

  v2_sort_inputs = [
      {"label": b["label"], "df": b["df_raw"]} for b in batch_entries
  ]
  v2_bucket_sig = (
      f"{batch_cfg_v2['manual_logic']}:{batch_cfg_v2['bucket_mode']}:"
      f"{batch_cfg_v2['shift_start_hour']}:{batch_cfg_v2['time_col']}"
  )
  ordered_v2_slices, _ = _sort_and_adjust_batches(
      batch_items=v2_sort_inputs,
      prefix_key=f"v2_bsort_{v2_dataset_pre_key}_{v2_bucket_sig}",
      lang=lang,
      time_anchor="min",
  )
  entry_by_lbl = {b["label"]: b for b in batch_entries}
  batch_entries = [
      entry_by_lbl[s["label"]]
      for s in ordered_v2_slices
      if s["label"] in entry_by_lbl
  ]
  for idx_new, b_e in enumerate(batch_entries):
    b_e["idx"] = idx_new

  common_numeric_cols = [
      c
      for c in batch_entries[0]["numeric_cols"]
      if all(c in b["numeric_cols"] for b in batch_entries[1:])
  ]
  union_numeric_cols = []
  for b in batch_entries:
    for c in b["numeric_cols"]:
      if c not in union_numeric_cols:
        union_numeric_cols.append(c)
  shared_pool_cols = (
      common_numeric_cols if common_numeric_cols else union_numeric_cols
  )

  merged_spec_info = {
      "lsl": None,
      "target": None,
      "usl": None,
      "spec_cols": set(),
  }
  for b in batch_entries:
    for k_sp in ("lsl", "target", "usl"):
      if merged_spec_info[k_sp] is None and b["spec_info"][k_sp] is not None:
        merged_spec_info[k_sp] = b["spec_info"][k_sp]
    merged_spec_info["spec_cols"].update(b["spec_info"]["spec_cols"])

  measurement_candidates = [
      c for c in shared_pool_cols if c not in merged_spec_info["spec_cols"]
  ] or shared_pool_cols
  _, inferred_groups = infer_parameter_groups(measurement_candidates)

  dataset_key = (
      "||".join(f"{b['file_name']}::{b['sheet']}" for b in batch_entries)
      + f"::bmode={batch_cfg_v2['mode_choice']}:{batch_cfg_v2['manual_logic']}"
      + f":{batch_cfg_v2['bucket_mode']}:{batch_cfg_v2['shift_start_hour']}"
  )

  if st.session_state.get("v2_active_dataset_key") != dataset_key:
    st.session_state["v2_active_dataset_key"] = dataset_key
    st.session_state["v2_project_groups_map"] = {
        k: list(v) for k, v in inferred_groups.items()
    }
    st.session_state["v2_draft_projects"] = []
    st.session_state["v2_confirmed_projects"] = []
    st.session_state["v2_confirmed_groups_snapshot"] = {}
    st.session_state["v2_selection_dirty"] = False
    st.session_state["v2_project_specs_map"] = {}

  proj_map = st.session_state.setdefault(
      "v2_project_groups_map", {k: list(v) for k, v in inferred_groups.items()}
  )
  available_proj_names = list(proj_map.keys())
  draft_default = [
      p
      for p in st.session_state.get("v2_draft_projects", [])
      if p in available_proj_names
  ]

  selected_projects = st.sidebar.multiselect(
      t("proj_sel_v2"),
      options=available_proj_names,
      default=draft_default,
      placeholder="请手动选择需要对比的项目..."
      if lang == "zh"
      else "Select target groups...",
      key=f"v2_ms_draft_projects_{dataset_key}",
  )
  st.session_state["v2_draft_projects"] = selected_projects

  cols_changed_in_expander = False
  with st.sidebar.expander(t("exp_cols"), expanded=False):
    for p_name in available_proj_names:
      updated_cols = st.multiselect(
          f"[{p_name}]",
          options=shared_pool_cols,
          default=[c for c in proj_map[p_name] if c in shared_pool_cols],
          key=f"v2_cols_for_{dataset_key}_{p_name}",
      )
      if updated_cols and updated_cols != proj_map[p_name]:
        proj_map[p_name] = updated_cols
        cols_changed_in_expander = True

  prev_confirmed = st.session_state.get("v2_confirmed_projects", [])
  prev_snapshot = st.session_state.get("v2_confirmed_groups_snapshot", {})
  current_selected_non_empty = [
      p for p in selected_projects if len(proj_map.get(p, [])) > 0
  ]
  current_snapshot = {
      p: list(proj_map.get(p, [])) for p in current_selected_non_empty
  }
  if (
      current_selected_non_empty != prev_confirmed
      or current_snapshot != prev_snapshot
      or cols_changed_in_expander
  ):
    st.session_state["v2_selection_dirty"] = True

  specs_map = st.session_state.setdefault("v2_project_specs_map", {})
  for p_name in current_selected_non_empty:
    p_key = f"{dataset_key}::{p_name}"
    if p_key not in specs_map:
      rl, rt, ru = _v2_compute_recommended_spec_multi(
          batch_entries, proj_map[p_name], merged_spec_info
      )
      specs_map[p_key] = {"lsl": rl, "target": rt, "usl": ru}

  def _reestimate_all_v2_specs(
      p_names_list, b_list_ref, p_map_ref, sp_ref, ds_k
  ):
    for pn in p_names_list:
      pk = f"{ds_k}::{pn}"
      rl, rt, ru = _v2_compute_recommended_spec_multi(
          b_list_ref, p_map_ref[pn], sp_ref
      )
      specs_map[pk] = {"lsl": rl, "target": rt, "usl": ru}
      st.session_state[f"v2_spec_lsl_{pk}"] = rl
      st.session_state[f"v2_spec_tgt_{pk}"] = rt
      st.session_state[f"v2_spec_usl_{pk}"] = ru

  generate_clicked = st.sidebar.button(
      t("btn_gen"),
      key=f"v2_btn_gen_charts_{dataset_key}",
      type="primary",
      use_container_width=True,
  )

  st.sidebar.header(t("sec2_v2"))
  flat_spec_values = (
      _render_flat_spec_editor(
          projects_list=current_selected_non_empty,
          dataset_key=dataset_key,
          prefix_tag="v2",
          specs_map=specs_map,
          reest_callback=_reestimate_all_v2_specs,
          reest_args_builder=lambda plist: (
              list(plist),
              batch_entries,
              proj_map,
              merged_spec_info,
              dataset_key,
          ),
          lang=lang,
      )
      if current_selected_non_empty
      else {}
  )

  confirmed_v2_base_titles = st.session_state.setdefault(
      "v2_confirmed_base_titles", {}
  )

  def _sync_v2_base_titles(target_list):
    for pn in target_list:
      dk = f"v2_base_title_draft_{pn}"
      if dk in st.session_state:
        val = str(st.session_state[dk]).strip()
        confirmed_v2_base_titles[pn] = val if val else pn
      elif pn not in confirmed_v2_base_titles:
        confirmed_v2_base_titles[pn] = pn

  if generate_clicked:
    st.session_state["v2_confirmed_projects"] = list(current_selected_non_empty)
    st.session_state["v2_confirmed_groups_snapshot"] = {
        p: list(proj_map.get(p, [])) for p in current_selected_non_empty
    }
    st.session_state["v2_selection_dirty"] = False
    _sync_v2_base_titles(current_selected_non_empty)
    for p_name in current_selected_non_empty:
      p_key = f"{dataset_key}::{p_name}"
      if p_name in flat_spec_values:
        cand_l, cand_t, cand_u = flat_spec_values[p_name]
      else:
        cand_l = _safe_float_from_state(
            f"v2_spec_lsl_{p_key}", specs_map[p_key]["lsl"]
        )
        cand_t = _safe_float_from_state(
            f"v2_spec_tgt_{p_key}", specs_map[p_key]["target"]
        )
        cand_u = _safe_float_from_state(
            f"v2_spec_usl_{p_key}", specs_map[p_key]["usl"]
        )
      if cand_l < cand_u:
        specs_map[p_key] = {
            "lsl": float(cand_l),
            "target": float(cand_t),
            "usl": float(cand_u),
        }

  if st.session_state.get("v2_selection_dirty", False):
    render_v2_header()
    if not current_selected_non_empty:
      render_selection_callout(
          t("pick_proj_prompt_v2"), available_proj_names, lang=lang
      )
    else:
      st.warning(
          f"选择已变更，请点击左侧「{t('btn_gen')}」应用。"
          if lang == "zh"
          else f"Selection changed. Click '{t('btn_gen')}' on the left to apply."
      )
    st.stop()

  confirmed_projects = [
      p
      for p in st.session_state.get("v2_confirmed_projects", [])
      if p in available_proj_names and len(proj_map.get(p, [])) > 0
  ]
  if not confirmed_projects:
    render_v2_header()
    render_selection_callout(
        t("pick_proj_prompt_v2"), available_proj_names, lang=lang
    )
    st.stop()

  st.sidebar.header(t("sec3_title"))
  first_conf_key = f"{dataset_key}::{confirmed_projects[0]}"
  active_ref_lsl = float(specs_map[first_conf_key]["lsl"])
  active_ref_usl = float(specs_map[first_conf_key]["usl"])

  spike_mode = st.sidebar.selectbox(
      t("spike_label"),
      options=[
          "智能抗差识别（偏离中位数 N 倍 MAD）",
          "按各项目 SPEC 公差倍数识别",
          "自定义单点有效数值区间",
          "不启用单点屏蔽",
      ],
      index=0,
      key=f"v2_spike_mode_{dataset_key}",
  )
  spike_param_val = 15.0
  pt_min_val, pt_max_val = None, None
  if spike_mode == "智能抗差识别（偏离中位数 N 倍 MAD）":
    sp_c1, sp_c2 = st.sidebar.columns([1.15, 1.35])
    spike_param_val = sp_c1.number_input(
        "MAD 倍数",
        min_value=3.0,
        max_value=200.0,
        value=15.0,
        step=1.0,
        key=f"v2_mad_mult_{dataset_key}",
    )
    spike_action = sp_c2.selectbox(
        "异常点处理",
        options=["置空该单元格（保留行内其他列）", "剔除包含异常点的整行"],
        index=0,
        key=f"v2_sp_act_mad_{dataset_key}",
    )
  elif spike_mode == "按各项目 SPEC 公差倍数识别":
    sp_c1, sp_c2 = st.sidebar.columns([1.15, 1.35])
    spike_param_val = sp_c1.number_input(
        "公差倍数",
        min_value=1.0,
        max_value=50.0,
        value=3.0,
        step=0.5,
        key=f"v2_tol_mult_{dataset_key}",
    )
    spike_action = sp_c2.selectbox(
        "异常点处理",
        options=["置空该单元格（保留行内其他列）", "剔除包含异常点的整行"],
        index=0,
        key=f"v2_sp_act_tol_{dataset_key}",
    )
  elif spike_mode == "自定义单点有效数值区间":
    sp_c1, sp_c2 = st.sidebar.columns(2)
    pt_min_val = sp_c1.number_input(
        "单点最小值",
        value=float(active_ref_lsl - (active_ref_usl - active_ref_lsl)),
        format="%.4f",
        key=f"v2_pt_min_{dataset_key}",
    )
    pt_max_val = sp_c2.number_input(
        "单点最大值",
        value=float(active_ref_usl + (active_ref_usl - active_ref_lsl)),
        format="%.4f",
        key=f"v2_pt_max_{dataset_key}",
    )
    spike_action = sp_c2.selectbox(
        "异常点处理",
        options=["置空该单元格（保留行内其他列）", "剔除包含异常点的整行"],
        index=0,
        key=f"v2_sp_act_rng_{dataset_key}",
    )
  else:
    spike_action = "置空该单元格（保留行内其他列）"

  exclude_ranges_str = st.sidebar.text_input(
      t("excl_rows"),
      value="",
      placeholder="1-250, 600-630",
      key=f"v2_excl_rows_{dataset_key}",
  )
  filter_mode = st.sidebar.selectbox(
      t("filter_label"),
      options=[
          "不屏蔽（保留全部行）",
          "按各项目 SPEC 范围过滤",
          "按自定义范围过滤（超出设定区间屏蔽）",
      ],
      index=0,
      key=f"v2_filter_mode_{dataset_key}",
  )
  custom_min, custom_max = None, None
  if filter_mode == "按自定义范围过滤（超出设定区间屏蔽）":
    c_min, c_max = st.sidebar.columns(2)
    custom_min = c_min.number_input(
        "允许最小值",
        value=float(active_ref_lsl),
        format="%.4f",
        key=f"v2_c_min_{dataset_key}",
    )
    custom_max = c_max.number_input(
        "允许最大值",
        value=float(active_ref_usl),
        format="%.4f",
        key=f"v2_c_max_{dataset_key}",
    )
    if custom_min >= custom_max:
      st.sidebar.error("Min must be less than Max.")
      st.stop()

  sample_range_mode = st.sidebar.selectbox(
      t("range_align"),
      options=[
          "全量保留（各批次独立清洗）",
          "对齐最短批次样本数（截断到 Min N）",
          "自定义有效样本序号区间 (Start..End)",
      ],
      index=0,
      key=f"v2_range_mode_{dataset_key}",
  )
  custom_seq_start, custom_seq_end = 1, 1000000
  if sample_range_mode == "自定义有效样本序号区间 (Start..End)":
    sr1, sr2 = st.sidebar.columns(2)
    custom_seq_start = int(
        sr1.number_input(
            "Start N",
            min_value=1,
            value=1,
            step=1,
            key=f"v2_seq_start_{dataset_key}",
        )
    )
    custom_seq_end = int(
        sr2.number_input(
            "End N",
            min_value=custom_seq_start,
            value=5000,
            step=100,
            key=f"v2_seq_end_{dataset_key}",
        )
    )

  batch_labels_all = [b["label"] for b in batch_entries]
  st.sidebar.markdown("---")
  with st.sidebar.expander(
      "西格玛 / CPK 波动校准" if lang == "zh" else "Sigma / CPK Tuning",
      expanded=False,
  ):
    sigma_target_proj = st.selectbox(
        "校准作用项目" if lang == "zh" else "Target Group",
        options=["全部已选项目"] + confirmed_projects,
        index=0,
        key=f"v2_sig_proj_{dataset_key}",
    )
    sigma_target_batch = st.selectbox(
        "校准作用批次" if lang == "zh" else "Target Batch",
        options=["全部对比批次"] + batch_labels_all,
        index=0,
        key=f"v2_sig_batch_{dataset_key}",
    )
    enable_sigma_tuning = st.checkbox(
        "启用西格玛校准" if lang == "zh" else "Enable Sigma Tuning",
        value=False,
        key=f"v2_en_sig_{dataset_key}",
    )
    tuning_mode = st.radio(
        "校准方式" if lang == "zh" else "Mode",
        options=["直接指定目标西格玛 (σ)", "按目标 CPK 自动推算西格玛"],
        index=0,
        key=f"v2_tun_mode_{dataset_key}",
    )
    center_align_pct = st.slider(
        "均值向 Target 居中比例 (%)" if lang == "zh" else "Centering (%)",
        min_value=0,
        max_value=100,
        value=0,
        step=5,
        key=f"v2_ctr_pct_{dataset_key}",
    )
    if tuning_mode == "直接指定目标西格玛 (σ)":
      manual_target_sigma = st.number_input(
          "目标组内西格玛 (Target Within σ)",
          min_value=0.000001,
          value=0.020000,
          format="%.6f",
          key=f"v2_man_sig_{dataset_key}",
      )
      target_cpk_goal = 1.33
    else:
      manual_target_sigma = None
      target_cpk_goal = st.selectbox(
          "目标 CPK 标准",
          options=[1.33, 1.50, 1.67, 2.00],
          index=0,
          key=f"v2_tgt_cpk_{dataset_key}",
      )

  bundles_by_project = _v2_build_project_bundles(
      batch_entries=batch_entries,
      confirmed_projects=confirmed_projects,
      proj_map=proj_map,
      specs_map=specs_map,
      dataset_key=dataset_key,
      spike_mode=spike_mode,
      spike_param_val=float(spike_param_val),
      spike_action=spike_action,
      pt_min_val=pt_min_val,
      pt_max_val=pt_max_val,
      exclude_ranges_str=exclude_ranges_str,
      filter_mode=filter_mode,
      custom_min=custom_min,
      custom_max=custom_max,
      sample_range_mode=sample_range_mode,
      custom_seq_start=custom_seq_start,
      custom_seq_end=custom_seq_end,
      enable_sigma_tuning=enable_sigma_tuning,
      sigma_target_proj=sigma_target_proj,
      sigma_target_batch=sigma_target_batch,
      center_align_pct=int(center_align_pct),
      tuning_mode=tuning_mode,
      manual_target_sigma=manual_target_sigma,
      target_cpk_goal=float(target_cpk_goal),
  )

  if not bundles_by_project:
    st.error("Insufficient valid data points across batches.")
    st.stop()

  ready_projects = list(bundles_by_project.keys())
  render_v2_header()

  top_title_col, top_border_col = st.columns([4.4, 1.0])
  with top_title_col:
    _render_flat_group_names_panel(
        ready_projects=ready_projects,
        confirmed_dict=confirmed_v2_base_titles,
        sync_callback=_sync_v2_base_titles,
        btn_key="v2_base_title",
        dataset_key=dataset_key,
        lang=lang,
    )
  with top_border_col:
    show_outer_border = st.checkbox(
        t("border_chk"), value=True, key=f"v2_show_border_{dataset_key}"
    )

  for p_name in ready_projects:
    if p_name not in confirmed_v2_base_titles:
      dk = f"v2_base_title_draft_{p_name}"
      val = str(st.session_state.get(dk, "")).strip()
      confirmed_v2_base_titles[p_name] = val if val else p_name

  def get_v2_project_titles(p_name):
    base_n = (
        str(confirmed_v2_base_titles.get(p_name, p_name)).strip() or p_name
    )
    return _build_v2_titles_from_base(base_n, lang=lang)

  v2_color_by_batch = batch_cfg_v2["color_by_batch"]

  zip_state_key = f"v2_zip_bytes_{dataset_key}"
  zip_sig_key = f"v2_zip_sig_{dataset_key}"
  cur_zip_sig = (
      "|".join(
          f"{pn}:{confirmed_v2_base_titles.get(pn, pn)}:"
          + ",".join(
              f"{lbl}={bundles_by_project[pn][lbl]['fp']}"
              for lbl in batch_labels_all
              if lbl in bundles_by_project[pn]
          )
          for pn in ready_projects
      )
      + f"|dpi={active_dpi}|border={show_outer_border}|lang={lang}|cbb={v2_color_by_batch}"
  )
  if st.button(t("zip_btn_v2"), key=f"v2_prep_zip_{dataset_key}"):
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
      for p_name in ready_projects:
        p_batch_dict = bundles_by_project[p_name]
        t_cmp, t_hist, t_trend, _, _ = get_v2_project_titles(p_name)
        safe_p = re.sub(r'[\\/*?:"<>|]', "_", p_name)
        zf.writestr(
            f"{safe_p}/{safe_p}_MultiBatch_CPK.png",
            cached_v2_multi_batch_comparison_png(
                tuple(batch_labels_all),
                p_batch_dict,
                t_cmp,
                show_outer_border,
                lang=lang,
                color_by_batch=v2_color_by_batch,
                dpi_val=active_dpi,
            ),
        )
        zf.writestr(
            f"{safe_p}/{safe_p}_Grouped_Histogram.png",
            cached_v2_grouped_histogram_png(
                tuple(batch_labels_all),
                p_batch_dict,
                t_hist,
                30,
                "Count",
                True,
                True,
                show_outer_border,
                lang=lang,
                color_by_batch=v2_color_by_batch,
                dpi_val=active_dpi,
            ),
        )
        zf.writestr(
            f"{safe_p}/{safe_p}_MeanTrend_Comparison.png",
            cached_v2_multi_batch_mean_trend_png(
                tuple(batch_labels_all),
                p_batch_dict,
                t_trend,
                show_outer_border,
                lang=lang,
                color_by_batch=v2_color_by_batch,
                dpi_val=active_dpi,
            ),
        )
    st.session_state[zip_state_key] = zip_buf.getvalue()
    st.session_state[zip_sig_key] = cur_zip_sig

  if (
      st.session_state.get(zip_state_key)
      and st.session_state.get(zip_sig_key) == cur_zip_sig
  ):
    st.download_button(
        t("zip_dl"),
        data=st.session_state[zip_state_key],
        file_name=f"MultiBatch_Comparison_Charts_{active_dpi}dpi.zip",
        mime="application/zip",
        key=f"v2_dl_zip_{dataset_key}",
    )

  proj_tabs = st.tabs(ready_projects)
  for p_tab, p_name in zip(proj_tabs, ready_projects):
    with p_tab:
      p_batch_dict = bundles_by_project[p_name]
      active_labels = [
          lbl for lbl in batch_labels_all if lbl in p_batch_dict
      ]
      t_cmp, t_hist, t_trend, t_cap_base, t_box_base = get_v2_project_titles(
          p_name
      )
      safe_prefix = re.sub(r'[\\/*?:"<>|]', "_", p_name)

      kpi_rows = []
      for lbl in active_labels:
        b = p_batch_dict[lbl]
        kpi_rows.append({
            "Batch" if lang == "en" else "批次": lbl,
            "Valid Rows" if lang == "en" else "有效行数": len(b["df_clean"]),
            "Sample N" if lang == "en" else "总样本 N": b["total_n"],
            "Masked Pts" if lang == "en" else "屏蔽单点": b["masked_cells"],
            "Mean" if lang == "en" else "均值": round(b["sample_mean"], 4),
            "StDev(Wi)" if lang == "en" else "组内σ": round(b["std_within"], 5),
            "StDev(Ov)" if lang == "en" else "整体σ": round(b["std_overall"], 5),
            "CPK": round(b["cpk"], 2) if np.isfinite(b["cpk"]) else None,
            "PPK": round(b["ppk"], 2) if np.isfinite(b["ppk"]) else None,
            "Total PPM": round(b["obs_total"], 1),
        })
      st.dataframe(pd.DataFrame(kpi_rows), width="stretch", hide_index=True)

      v2_t_cmp, v2_t_single, v2_t_data = st.tabs(
          [t("v2_tab_cmp"), t("v2_tab_single"), t("v2_tab_data")]
      )

      with v2_t_cmp:
        png_cmp = cached_v2_multi_batch_comparison_png(
            tuple(active_labels),
            p_batch_dict,
            t_cmp,
            show_outer_border,
            lang=lang,
            color_by_batch=v2_color_by_batch,
            dpi_val=active_dpi,
        )
        st.image(png_cmp, width="stretch")
        render_chart_action_bar(
            png_cmp,
            f"{safe_prefix}_MultiBatch_CPK_{active_dpi}dpi.png",
            f"v2_cmp_{dataset_key}_{p_name}",
        )

        st.markdown("---")
        hc1, hc2, hc3, hc4, hc5 = st.columns([1.2, 1.3, 1.0, 1.0, 1.1])
        hist_bins = hc1.slider(
            "Bins",
            min_value=10,
            max_value=80,
            value=30,
            key=f"v2_hbins_{dataset_key}_{p_name}",
        )
        hist_y = hc2.selectbox(
            "Y Metric",
            options=["Count", "Density"],
            index=0,
            key=f"v2_hy_{dataset_key}_{p_name}",
        )
        hist_fit = hc3.checkbox(
            "Normal Fit",
            value=True,
            key=f"v2_hfit_{dataset_key}_{p_name}",
        )
        hist_spec = hc4.checkbox(
            "SPEC Lines",
            value=True,
            key=f"v2_hspec_{dataset_key}_{p_name}",
        )
        hist_x_mode = hc5.selectbox(
            "X-Axis",
            options=["Auto", "Manual"],
            index=0,
            key=f"v2_hx_{dataset_key}_{p_name}",
        )
        all_v_concat = np.concatenate(
            [p_batch_dict[l]["all_valid_vals"] for l in active_labels]
        )
        h_xmin, h_xmax = None, None
        if hist_x_mode == "Manual":
          hx1, hx2, _ = st.columns([1.2, 1.2, 3.6])
          h_xmin = hx1.number_input(
              "Hist X-Min",
              value=round(float(np.min(all_v_concat)), 4),
              format="%.4f",
              key=f"v2_hxmin_{dataset_key}_{p_name}",
          )
          h_xmax = hx2.number_input(
              "Hist X-Max",
              value=round(float(np.max(all_v_concat)), 4),
              format="%.4f",
              key=f"v2_hxmax_{dataset_key}_{p_name}",
          )
        png_hist = cached_v2_grouped_histogram_png(
            tuple(active_labels),
            p_batch_dict,
            t_hist,
            hist_bins,
            hist_y,
            hist_fit,
            hist_spec,
            show_outer_border,
            hist_x_mode,
            h_xmin,
            h_xmax,
            lang=lang,
            color_by_batch=v2_color_by_batch,
            dpi_val=active_dpi,
        )
        st.image(png_hist, width="stretch")
        render_chart_action_bar(
            png_hist,
            f"{safe_prefix}_Grouped_Histogram_{active_dpi}dpi.png",
            f"v2_hist_{dataset_key}_{p_name}",
        )

        st.markdown("---")
        png_trend = cached_v2_multi_batch_mean_trend_png(
            tuple(active_labels),
            p_batch_dict,
            t_trend,
            show_outer_border,
            lang=lang,
            color_by_batch=v2_color_by_batch,
            dpi_val=active_dpi,
        )
        st.image(png_trend, width="stretch")
        render_chart_action_bar(
            png_trend,
            f"{safe_prefix}_MeanTrend_Comparison_{active_dpi}dpi.png",
            f"v2_trend_{dataset_key}_{p_name}",
        )

      with v2_t_single:
        chosen_batch_lbl = st.selectbox(
            "Select Batch" if lang == "en" else "选择批次",
            options=active_labels,
            key=f"v2_single_sel_{dataset_key}_{p_name}",
        )
        b_single = p_batch_dict[chosen_batch_lbl]
        safe_b = re.sub(r'[\\/*?:"<>|]', "_", chosen_batch_lbl)
        s_col1, s_col2 = st.columns(2)
        with s_col1:
          png_s_cap = cached_capability_png(
              b_single["fp"],
              b_single,
              f"{chosen_batch_lbl} - {t_cap_base}",
              9.6,
              7.2,
              show_outer_border,
              dpi_val=active_dpi,
          )
          st.image(png_s_cap, width="stretch")
          render_chart_action_bar(
              png_s_cap,
              f"{safe_prefix}_{safe_b}_CPK_{active_dpi}dpi.png",
              f"v2_scap_{dataset_key}_{p_name}_{chosen_batch_lbl}",
          )
        with s_col2:
          png_s_box = cached_box_png(
              b_single["fp"],
              b_single,
              f"{chosen_batch_lbl} - {t_box_base}",
              9.6,
              7.2,
              False,
              False,
              False,
              4,
              show_outer_border,
              dpi_val=active_dpi,
          )
          st.image(png_s_box, width="stretch")
          render_chart_action_bar(
              png_s_box,
              f"{safe_prefix}_{safe_b}_BoxPlot_{active_dpi}dpi.png",
              f"v2_sbox_{dataset_key}_{p_name}_{chosen_batch_lbl}",
          )

      with v2_t_data:
        load_v2_data = st.checkbox(
            t("load_data_chk"),
            value=False,
            key=f"v2_load_data_{dataset_key}_{p_name}",
        )
        if load_v2_data:
          excel_buf = io.BytesIO()
          with pd.ExcelWriter(excel_buf, engine="openpyxl") as writer:
            pd.DataFrame(kpi_rows).to_excel(
                writer, sheet_name="Summary_KPI", index=False
            )
            for lbl in active_labels:
              sh_name = re.sub(r'[\\/*?:\[\]]', "_", str(lbl))[:31]
              df_exp = p_batch_dict[lbl]["df_clean"].drop(
                  columns=["_Row_Mean_"], errors="ignore"
              )
              df_exp.to_excel(writer, sheet_name=sh_name, index=False)
          excel_buf.seek(0)
          st.download_button(
              t("dl_btn"),
              data=excel_buf,
              file_name=f"{safe_prefix}_MultiBatch_Comparison.xlsx",
              mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
              key=f"v2_dl_xlsx_{dataset_key}_{p_name}",
          )
          for lbl in active_labels:
            st.markdown(f"**{lbl}**")
            st.dataframe(
                p_batch_dict[lbl]["df_clean"].drop(
                    columns=["_Row_Mean_"], errors="ignore"
                ),
                width="stretch",
            )
        else:
          total_v2_rows = sum(
              len(p_batch_dict[lbl]["df_clean"]) for lbl in active_labels
          )
          st.info(
              f"当前已跳过多批次明细表格渲染与 Excel 打包（合计有效 **{total_v2_rows}** 行）。勾选上方复选框即可查看或导出。"
              if lang == "zh"
              else f"Multi-batch detail tables & Excel export skipped (**{total_v2_rows}** valid rows)."
          )


# ==================== 主入口分发 ====================
if st.session_state.get("app_mode") == "v1":
  run_v1_app()
elif st.session_state.get("app_mode") == "v2":
  run_v2_app()
else:
  render_landing_page()