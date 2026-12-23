/** Keep legacy image tool identifiers readable in current and saved execution rows. */
export function toolCallDisplayName(name: string): string {
  return ['dalle_image_generator', 'image_generation'].includes(name.toLowerCase())
    ? 'image_generation'
    : name;
}

/** F017 tools for querying a data source. */
export const DATA_SOURCE_TOOL_I18N: Record<string, string> = {
  list_data_tables: 'com_tools_list_data_tables',
  describe_data_table: 'com_tools_describe_data_table',
  query_data: 'com_tools_query_data',
};

/** What a data source tool is doing, in the words of the person asking. Failures use the generic wording. */
export const DATA_SOURCE_STEP_I18N: Record<string, { running: string; done: string }> = {
  list_data_tables: { running: 'dataAnswer.listing', done: 'dataAnswer.listed' },
  describe_data_table: { running: 'dataAnswer.describing', done: 'dataAnswer.described' },
  query_data: { running: 'dataAnswer.querying', done: 'dataAnswer.queried' },
};
