// An expression for an authorized browser agent's page.evaluate().
// Reads only rendered public rows. Does not navigate, fetch, click, or inspect storage.
() => {
  "use strict";
  if (location.href !== "https://www1.hkexnews.hk/listedco/listconews/index/lci.html?lang=zh")
    throw Error("Open the Chinese latest announcements list");
  const headers = [...document.querySelectorAll("thead tr")].filter(el =>
    el.getClientRects().length && el.innerText.trim().startsWith("發放時間"));
  if (headers.length !== 1) throw Error("Check the published table headings");
  const table = headers[0].closest("table");
  const items = [...table.querySelectorAll("tbody tr")].filter(el => el.getClientRects().length).map(row => {
    const cells = [...row.cells].map(c => c.innerText.trim());
    const links = [...row.querySelectorAll('a[href*="/listedco/listconews/"]')]
      .filter(el => el.getClientRects().length);
    if (links.length !== 1 || cells.length !== 4) throw Error("Unexpected release row");
    return {cells, title:links[0].innerText.trim(), url:links[0].href};
  });
  if (!items.length) throw Error("Check table availability");
  return {url:location.href, columns:[headers[0].innerText], items, time:new Date().toISOString()};
};
