/** Keep legacy image tool identifiers readable in current and saved execution rows. */
export function toolCallDisplayName(name: string): string {
  return ['dalle_image_generator', 'image_generation'].includes(name.toLowerCase())
    ? 'image_generation'
    : name;
}

/** F017 tools for querying a data source. */
export const DATA_SOURCE_TOOL_I18N: Record<string, string> = {
  list_data_tables: 'shared:run_steps.list_data_tables',
  describe_data_table: 'shared:run_steps.describe_data_table',
  query_data: 'shared:run_steps.query_data',
};

/** What a data source tool is doing, in the words of the person asking. Failures use the generic wording. */
export const DATA_SOURCE_STEP_I18N: Record<string, { running: string; done: string }> = {
  list_data_tables: { running: 'shared:data_answer.listing', done: 'shared:data_answer.listed' },
  describe_data_table: { running: 'shared:data_answer.describing', done: 'shared:data_answer.described' },
  query_data: { running: 'shared:data_answer.querying', done: 'shared:data_answer.queried' },
};
