import { labelCells } from './table';

test('every cell is labelled with its column heading for the phone layout', () => {
  const host = document.createElement('div');
  host.innerHTML = `<table>
    <thead><tr><th>Name</th><th>Plan</th><th></th></tr></thead>
    <tbody>
      <tr><td>Bheemas Cafe</td><td>Business</td><td><button>Open</button></td></tr>
      <tr><td colspan="3">Nothing here yet</td></tr>
    </tbody></table>`;
  const table = host.querySelector('table');
  labelCells(table);
  const cells = [...table.querySelectorAll('tbody tr:first-child td')].map(td => td.getAttribute('data-label'));
  expect(cells).toEqual(['Name', 'Plan', '']);
  expect(table.querySelector('td[colspan]').getAttribute('data-label')).toBe('');
});
