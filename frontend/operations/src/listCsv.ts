import { cell, saveText } from "./reportCsv";

const MAX_PAGES = 100;                          // 100 pages of 50 rows

/** Every row that matches, one page after another. `cut` is true when there were more than fit. */
export async function allRows<T>(page: (cursor?: string) => Promise<{ rows: T[]; next?: string | null }>): Promise<{ rows: T[]; cut: boolean }> {
  const rows: T[] = [];
  let cursor: string | undefined;
  for (let i = 0; i < MAX_PAGES; i++) {
    const got = await page(cursor);
    rows.push(...got.rows);
    if (!got.next) return { rows, cut: false };
    cursor = got.next;
  }
  return { rows, cut: true };
}

/** Save as a spreadsheet file. Cells are made safe (no formulas), amounts keep two decimals. */
export function saveCsv(name: string, header: string[], rows: (string | number | null)[][]) {
  const text = [header, ...rows].map((r) => r.map(cell).join(",")).join("\r\n") + "\r\n";
  saveText(`${name}-${new Date().toISOString().slice(0, 10)}.csv`, text);
}
