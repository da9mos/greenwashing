import fs from 'node:fs/promises';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { FileBlob, SpreadsheetFile, Workbook } from '@oai/artifact-tool';

const [input, output] = process.argv.slice(2);
const data = JSON.parse(await fs.readFile(input, 'utf8'));
const workbook = Workbook.create();
const annual = data.layout === 'annual';
const register = data.layout === 'annual' && data.mode === 'register';
const headerRow = annual ? 1 : 3;
const lastColumn = register ? 'I' : 'F';
const widths = register && data.sheets.some(s => s.evidenceLinks) ? [52, 555, 152, 145, 69, 184, 183, 368, 150] :
  register ? [58, 555, 155, 141, 80, 156, 142, 194, 154] :
  annual ? [45, 520, 140, 60, 145, 530] : [57, 510, 153, 100, 185, 433];
const endBySheet = new Map();
const link = (url, label) => {
  if (!/^https?:$/.test(new URL(url).protocol)) throw new Error('Invalid source URL');
  // Excel limits HYPERLINK addresses to 255 characters. Restore UTF-8 letters
  // without decoding reserved URL syntax or changing the destination.
  if (url.length > 255) {
    const iri = url.replace(/(?:%[89a-f][0-9a-f])+/gi, part => decodeURIComponent(part));
    if (new URL(iri).href !== new URL(url).href || iri.length > 255) throw new Error('URL too long for Excel');
    url = iri;
  }
  const escape = text => text.replaceAll('"', '""');
  return `=HYPERLINK("${escape(url)}","${escape(label)}")`;
};

for (const [index, report] of data.sheets.entries()) {
  const sheet = workbook.worksheets.add(report.title);
  const end = headerRow + report.rows.length;
  sheet.showGridLines = false;
  if (!annual) {
    sheet.getRange('A1:F1').merge();
    sheet.getRange('A1').values = [[`${data.company} · ${report.id}`]];
    sheet.getRange('A2:F2').merge();
    sheet.getRange('A2').values = [[data.scope_note || (data.draft ? 'Промежуточная выгрузка' : 'Результаты проверки заявлений')]];
    sheet.getRange('A2:F2').format = { font: { name: 'Arial', size: 10, color: '#555555' }, wrapText: true, rowHeightPx: 30 };
  }
  sheet.getRange(`A${headerRow}:${lastColumn}${end}`).values = [data.headers, ...report.rows];
  if (report.rows.length) {
    const table = sheet.tables.add(`A${headerRow}:${lastColumn}${end}`, true, `Claims${index + 1}`);
    table.style = 'TableStyleLight1';
    table.showBandedRows = false;
    table.showFilterButton = true;
    const body = sheet.getRange(`A${headerRow + 1}:${lastColumn}${end}`);
    body.format.font = { name: 'Arial', size: 10, color: '#222222' };
    body.format.wrapText = true;
    body.format.verticalAlignment = 'top';
    if (register) {
      if (report.links.length !== report.rows.length) throw new Error('Missing sources');
      const sources = sheet.getRange(`C2:C${end}`);
      sources.formulas = report.links.map((url, n) => [link(url, report.rows[n][2])]);
      sources.format.font = { name: 'Arial', size: 10, color: '#1558AD', underline: 'single' };
      sheet.getRange(`C2:${lastColumn}${end}`).format.horizontalAlignment = 'center';
      body.format.verticalAlignment = 'center';
      sheet.getRange(`A2:A${end}`).format.horizontalAlignment = 'center';
      sheet.getRange(`F2:I${end}`).format.font = { name: 'Arial', size: 10, color: '#536578' };
      sheet.getRange(`F2:I${end}`).format.fill = '#F2F6FA';
      if (report.evidenceLinks) {
        if (report.evidenceLinks.length !== report.rows.length) throw new Error('Missing evidence labels');
        sheet.getRange(`H2:H${end}`).format.horizontalAlignment = 'left';
        report.evidenceLinks.forEach((url, n) => {
          if (!url) return;
          const cell = sheet.getCell(n+1, 8);
          cell.formulas = [[link(url, report.rows[n][8])]];
          cell.format.font = { name: 'Arial', size: 10, color: '#1558AD', underline: 'single' };
        });
      }
    }
    report.rows.forEach((row, n) => {
      const lines = Math.max(...row.map((value, i) => String(value).split('\n')
        .reduce((count, line) => count + Math.max(1, Math.ceil(line.length * 7 / (widths[i] - 14))), 0)));
      sheet.getRange(`A${n + headerRow + 1}:F${n + headerRow + 1}`).format.rowHeightPx = Math.min(540, Math.max(34, 20 * lines + 16));
    });
  }
  for (const range of (annual ? [`A1:${lastColumn}1`] : ['A1:F1', 'A3:F3'])) {
    sheet.getRange(range).format = {
      fill: '#173754', font: { name: 'Arial', size: 11, bold: true, color: '#FFFFFF' },
      rowHeightPx: register ? 48 : 34, verticalAlignment: 'center', wrapText: true,
    };
  }
  widths.forEach((width, i) => { sheet.getCell(headerRow - 1, i).format.columnWidthPx = width; });
  if (register) sheet.getRange('A1:I1').format.horizontalAlignment = 'center';
  sheet.freezePanes.freezeRows(headerRow);
  endBySheet.set(report.id, end);
}

const folder = path.resolve(output);
await fs.mkdir(folder, { recursive: false });
workbook.recalculate();
const filename = path.join(folder, annual ? `${data.company}.xlsx` : `Оценка_заявлений_${data.company}${data.draft ? '_черновик' : ''}.xlsx`);
await (await SpreadsheetFile.exportXlsx(workbook)).save(filename);
if (annual && !register && data.sheets.some(s => s.citations?.length)) {
  execFileSync('python3', [fileURLToPath(new URL('./annotate_company_workbook.py', import.meta.url)), filename, input], { stdio: 'pipe' });
}
const reopened = await SpreadsheetFile.importXlsx(await FileBlob.load(filename));
if (reopened.worksheets.items.length !== data.sheets.length) throw new Error('Missing XLSX tabs');
await fs.mkdir(path.join(folder, 'CSV'));
const escapeCell = value => '"' + String(value).replaceAll('"', '""') + '"';
for (const [index, report] of data.sheets.entries()) {
  const sheet = reopened.worksheets.getItemAt(index);
  const expected = [data.headers, ...report.rows];
  const actual = sheet.getRange(`A${headerRow}:${lastColumn}${endBySheet.get(report.id)}`).values;
  if (register && report.rows.length) {
    const formulas = sheet.getRange(`C2:C${report.rows.length + 1}`).formulas;
    const evidence = report.evidenceLinks && sheet.getRange(`I2:I${report.rows.length + 1}`).formulas;
    for (const [i, url] of report.links.entries()) {
      if (evidence && report.evidenceLinks[i] && evidence[i][0] !== link(report.evidenceLinks[i], report.rows[i][8])) {
        throw new Error('Evidence link changed on export');
      }
      if (formulas[i][0] !== link(url, report.rows[i][2])) throw new Error('Source changed on export');
    }
  }
  if (sheet.name !== report.title || JSON.stringify(actual) !== JSON.stringify(expected)) {
    throw new Error(`XLSX readback differs for ${report.id}`);
  }
  if (register && process.env.ESG_PREVIEW) {
    const range = `A1:I${Math.min(8, expected.length)}`;
    const preview = await reopened.render({ sheetName: sheet.name, range, scale: 1, format: "png" });
    const name = report.id + '.png';
    await fs.writeFile(path.join(process.env.ESG_PREVIEW, name), new Uint8Array(await preview.arrayBuffer()));
  }
  const csv = expected.map(row => row.map(escapeCell).join(register ? ',' : ';')).join('\n');
  await fs.writeFile(path.join(folder, 'CSV', `${report.id}.csv`), '\uFEFF' + csv + '\n');
}
console.log(JSON.stringify({ filename, sheets: data.sheets.length, rows: data.sheets.reduce((n, sheet) => n + sheet.rows.length, 0) }));
