export async function showEditModal(api, catalog, row) {
  const url = `/staff/catalogs/${catalog}/names/${row.id}`;
  const detail = await api.get(url);
  const form = await openModal(detail.body.name, detail.body.aliases);
  return api.put(url, form, { 'If-Match': detail.headers.get('etag') });
}
