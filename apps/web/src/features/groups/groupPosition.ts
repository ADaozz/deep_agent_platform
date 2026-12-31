export interface TimelinePosition {
  scrollTop: number;
  atBottom: boolean;
  anchor?: { id: string; offset: number; block?: boolean };
}

function timelineTop(list: HTMLDivElement) {
  return list.getBoundingClientRect().top + list.clientTop + (parseFloat(getComputedStyle(list).paddingTop) || 0);
}

function selectedRow(list: HTMLDivElement, id: string) {
  // parseGroupBlocks accepts only identifier characters.
  return list.querySelector<HTMLElement>(`[data-group-block="${id}"]`);
}

export function timelinePosition(list: HTMLDivElement, rows: Map<string, HTMLDivElement>, selected?: string): TimelinePosition {
  const scrollTop = list.scrollTop;
  const atBottom = list.clientHeight > 0 && list.scrollHeight - list.clientHeight - scrollTop <= 2;
  if (selected && list.clientHeight) {
    const rect = selectedRow(list, selected)?.getBoundingClientRect();
    const top = timelineTop(list);
    if (rect?.height && rect.bottom > top && rect.top < list.getBoundingClientRect().bottom) {
      return { scrollTop, atBottom: false, anchor: { id: selected, offset: rect.top - top, block: true } };
    }
  }
  if (!atBottom && scrollTop > 0) {
    const top = timelineTop(list);
    for (const [id, row] of rows) {
      const rect = row.getBoundingClientRect();
      if (rect.bottom > top) return { scrollTop, atBottom, anchor: { id, offset: rect.top - top } };
    }
  }
  return { scrollTop, atBottom };
}

export function restoreTimeline(list: HTMLDivElement, rows: Map<string, HTMLDivElement>, position: TimelinePosition) {
  const { anchor, atBottom, scrollTop } = position;
  const row = anchor && (anchor.block ? selectedRow(list, anchor.id) : rows.get(anchor.id));
  if (atBottom) list.scrollTop = list.scrollHeight;
  else if (anchor && row) {
    const top = timelineTop(list);
    const rect = row.getBoundingClientRect();
    if (anchor.block && !rect.height) return;
    const maxOffset = list.getBoundingClientRect().bottom - top - rect.height - 8;
    const offset = anchor.block ? Math.max(0, Math.min(anchor.offset, maxOffset)) : anchor.offset;
    list.scrollTop += rect.top - top - offset;
  } else list.scrollTop = scrollTop;
}
