export interface PageRangeParse {
  pages: number[];
  error: string | null;
}

// 还没读到文件页数时也要防止输入超大范围把界面卡住。
const MAX_PAGES_WITHOUT_TOTAL = 5000;

/**
 * 解析打印页码表达式，规则与后端 parse_page_range 保持一致：
 * 支持 `1-3,5`，中文逗号/顿号视为逗号，留空表示全部页。
 */
export function parsePageRange(
  text: string,
  totalPages?: number | null,
): PageRangeParse {
  const cleaned = text.replace(/[，、]/g, ',').trim();
  const hasTotal = Boolean(totalPages && totalPages > 0);

  if (!cleaned) {
    if (hasTotal) {
      return {
        pages: Array.from({ length: totalPages as number }, (_, index) => index + 1),
        error: null,
      };
    }
    return { pages: [], error: null };
  }

  const pages: number[] = [];
  const seen = new Set<number>();

  for (const rawChunk of cleaned.split(',')) {
    const chunk = rawChunk.trim();
    if (!chunk) {
      continue;
    }
    const match = /^(\d+)\s*(?:-\s*(\d+))?$/.exec(chunk);
    if (!match) {
      return {
        pages: [],
        error: `页码“${chunk}”看不懂，请写成“1-3,5”这样。`,
      };
    }

    let start = Number(match[1]);
    let end = match[2] === undefined ? start : Number(match[2]);
    if (start > end) {
      [start, end] = [end, start];
    }

    for (let page = start; page <= end; page += 1) {
      if (page < 1) {
        return { pages: [], error: `页码 ${page} 超出了范围。` };
      }
      if (hasTotal && page > (totalPages as number)) {
        return {
          pages: [],
          error: `页码 ${page} 超出了范围（这份文件共 ${totalPages} 页）。`,
        };
      }
      if (!hasTotal && page > MAX_PAGES_WITHOUT_TOTAL) {
        return {
          pages: [],
          error: `页码 ${page} 太大了，请先选择文件，或输入 ${MAX_PAGES_WITHOUT_TOTAL} 以内的页码。`,
        };
      }
      if (!seen.has(page)) {
        seen.add(page);
        pages.push(page);
      }
    }
  }

  if (!pages.length) {
    return { pages: [], error: '页码范围没有选中任何页面。' };
  }

  pages.sort((a, b) => a - b);
  return { pages, error: null };
}

/** 把页码集合压缩成 `1-3,5,8-10` 形式。 */
export function formatPageRange(pages: Iterable<number>): string {
  const sorted = [...new Set(pages)].filter((page) => page > 0).sort((a, b) => a - b);
  const parts: string[] = [];
  let index = 0;

  while (index < sorted.length) {
    const start = sorted[index];
    let end = start;
    while (index + 1 < sorted.length && sorted[index + 1] === end + 1) {
      index += 1;
      end = sorted[index];
    }
    parts.push(start === end ? String(start) : `${start}-${end}`);
    index += 1;
  }

  return parts.join(',');
}
