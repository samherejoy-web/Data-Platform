export type FieldRow = {
  id: string;
  key: string;
  label: string;
  entity: 'person' | 'company';
  type: string;
  group_name: string;
  synonyms: string[];
  filterable: boolean;
  sortable: boolean;
  visible: boolean;
  exportable: boolean;
  personal_data: boolean;
  min_plan: string | null;
  version: number;
  archived_at: string | null;
};

export const fieldTypes = [
  ['text', 'Text'],
  ['keyword', 'Keyword'],
  ['keyword_list', 'List of keywords'],
  ['integer', 'Whole number'],
  ['decimal', 'Decimal number'],
  ['boolean', 'Yes or no'],
  ['date', 'Date'],
  ['url', 'Web address'],
  ['email', 'Email'],
  ['phone', 'Phone'],
] as const;

export const typeLabel = (type: string) =>
  fieldTypes.find(([name]) => name === type)?.[1] ?? type;

export const switches = [
  ['visible', 'Customers see it'],
  ['exportable', 'Customers can export it'],
  ['filterable', 'Filter'],
  ['sortable', 'Sort'],
  ['personal_data', 'Personal data'],
] as const;
