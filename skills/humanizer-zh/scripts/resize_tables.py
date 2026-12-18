#!/usr/bin/env python3
"""按各列内容宽度比例调整 .docx 表格列宽，消除机械等宽排版。"""

import argparse
from pathlib import Path

import docx
from docx.oxml import OxmlElement
from docx.oxml.ns import qn


def char_width(text: str) -> int:
    """估算文本显示宽度：非 ASCII 字符计 2，ASCII 字符计 1。"""
    return sum(2 if ord(ch) > 127 else 1 for ch in text)


def has_merged_cells(tbl) -> bool:
    """检查表格是否包含横向或纵向合并单元格。"""
    for row in tbl._tbl.tr_lst:
        for tc in row.tc_lst:
            tc_pr = tc.tcPr
            if tc_pr is not None:
                if tc_pr.find(qn("w:gridSpan")) is not None or tc_pr.find(qn("w:vMerge")) is not None:
                    return True
    return False


def compute_col_widths(tbl, total_w: int) -> list[int]:
    """根据各列内容显示宽度计算目标列宽（单位：twips）。"""
    cols = len(tbl.columns)
    rows = len(tbl.rows)
    if cols <= 1 or rows == 0:
        return [total_w] * cols

    hdr_w, max_w, eff_w = [], [], []
    for c in range(cols):
        cell_widths = []
        for row in tbl.rows:
            lines = [line.strip() for line in row.cells[c].text.strip().split("\n") if line.strip()]
            cell_widths.append(max((char_width(line) for line in lines), default=0))
        h = cell_widths[0]
        avg = sum(cell_widths) / len(cell_widths)
        m = max(cell_widths)
        hdr_w.append(h)
        max_w.append(m)
        eff_w.append(0.35 * avg + 0.65 * m)

    # 10pt 字号基准：每半角单位约 105 twips，加上单元格左右边距与边框冗余约 360 twips
    char_twips = 105
    pad_twips = 360
    min_floor = 1150

    fit_w = [max(m * char_twips + pad_twips, min_floor) for m in max_w]
    min_w = [
        max((m if m <= 16 else h) * char_twips + pad_twips, min_floor)
        for h, m in zip(hdr_w, max_w)
    ]

    if sum(min_w) > total_w:
        scale = total_w / sum(min_w)
        widths = [int(round(w * scale)) for w in min_w]
    elif sum(fit_w) <= total_w:
        surplus = total_w - sum(fit_w)
        total_eff = sum(eff_w) or 1.0
        widths = [int(round(fit_w[i] + surplus * (eff_w[i] / total_eff))) for i in range(cols)]
    else:
        widths = list(min_w)
        remaining_w = total_w - sum(widths)
        locked = [widths[i] >= fit_w[i] for i in range(cols)]

        for _ in range(cols):
            free = [i for i in range(cols) if not locked[i]]
            if not free or remaining_w <= 0:
                break
            free_eff_sum = sum(eff_w[i] for i in free) or float(len(free))
            excess_found = False
            for i in free:
                add = remaining_w * (eff_w[i] / free_eff_sum)
                if widths[i] + add >= fit_w[i]:
                    used = fit_w[i] - widths[i]
                    widths[i] = fit_w[i]
                    remaining_w -= used
                    locked[i] = True
                    excess_found = True
            if not excess_found:
                for i in free:
                    widths[i] += int(round(remaining_w * (eff_w[i] / free_eff_sum)))
                remaining_w = 0
                break

    diff = total_w - sum(widths)
    if diff != 0:
        widest_idx = max(range(cols), key=lambda i: widths[i])
        widths[widest_idx] += diff

    return widths


def apply_col_widths(tbl, widths: list[int], total_w: int) -> None:
    """将计算后的列宽写入 w:tblW、w:tblLayout、w:tblGrid 与每个单元格的 w:tcW。"""
    tbl_pr = tbl._tbl.tblPr
    tbl_w = tbl_pr.find(qn("w:tblW"))
    if tbl_w is None:
        tbl_w = OxmlElement("w:tblW")
        tbl_pr.append(tbl_w)
    tbl_w.set(qn("w:w"), str(total_w))
    tbl_w.set(qn("w:type"), "dxa")

    tbl_layout = tbl_pr.find(qn("w:tblLayout"))
    if tbl_layout is None:
        tbl_layout = OxmlElement("w:tblLayout")
        tbl_pr.append(tbl_layout)
    tbl_layout.set(qn("w:type"), "fixed")

    for gc, w in zip(tbl._tbl.tblGrid.findall(qn("w:gridCol")), widths):
        gc.set(qn("w:w"), str(w))

    for row in tbl._tbl.tr_lst:
        for tc, w in zip(row.tc_lst, widths):
            tc_pr = tc.tcPr
            if tc_pr is None:
                tc_pr = OxmlElement("w:tcPr")
                tc.insert(0, tc_pr)
            tc_w = tc_pr.find(qn("w:tcW"))
            if tc_w is None:
                tc_w = OxmlElement("w:tcW")
                tc_pr.insert(0, tc_w)
            tc_w.set(qn("w:w"), str(w))
            tc_w.set(qn("w:type"), "dxa")


def resize_document_tables(input_path: Path, output_path: Path) -> tuple[int, int]:
    """调整文档中所有无合并单元格的表格列宽，返回 (已处理数, 跳过数)。"""
    doc = docx.Document(str(input_path))
    updated = 0
    skipped = 0
    for idx, tbl in enumerate(doc.tables):
        if has_merged_cells(tbl):
            print(f"T{idx:02d}: 包含合并单元格，已跳过")
            skipped += 1
            continue
        grid_cols = tbl._tbl.tblGrid.findall(qn("w:gridCol"))
        old_widths = [int(gc.get(qn("w:w"))) for gc in grid_cols]
        total_w = sum(old_widths) or 8732
        new_widths = compute_col_widths(tbl, total_w)
        apply_col_widths(tbl, new_widths, total_w)
        pcts = "/".join(f"{w / total_w * 100:.0f}%" for w in new_widths)
        print(f"T{idx:02d}: {old_widths} -> {new_widths} ({pcts})")
        updated += 1

    doc.save(str(output_path))
    return updated, skipped


def main() -> None:
    parser = argparse.ArgumentParser(description="按列内容比例重算 .docx 表格列宽")
    parser.add_argument("input", type=Path, help="输入 .docx 文件路径")
    parser.add_argument("-o", "--output", type=Path, help="输出 .docx 文件路径（默认覆写输入文件）")
    args = parser.parse_args()

    output = args.output or args.input
    updated, skipped = resize_document_tables(args.input, output)
    print(f"完成：已调整 {updated} 个表格，跳过 {skipped} 个表格 -> {output}")


if __name__ == "__main__":
    main()
