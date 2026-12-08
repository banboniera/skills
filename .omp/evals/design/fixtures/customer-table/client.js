export const pageSize = 100;

export function rowView(customer) {
  return {
    label: customer.name,
    phone: customer.phone,
    canRestore: customer.deletedAt !== null && customer.mergedIntoId === null,
    showMergedBadge: customer.mergedIntoId !== null,
  };
}

export const editableDetails = ["billingProfiles", "addresses", "notes"];
