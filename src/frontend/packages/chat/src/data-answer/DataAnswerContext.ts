import { createContext, useContext } from 'react';
import type { QueryResult } from './queryResult';
import type { ResultShape } from './resultShape';

export interface DrawnQuery {
  index: number;
  query: QueryResult;
  shape: ResultShape;
  /** Titles by column: what the model wrote in its table, else the result's own. */
  labels: string[];
}

export interface DataAnswerState {
  drawn: DrawnQuery[];
  /** Cells to emphasize; empty when nothing is pointed at. */
  active: ReadonlySet<string>;
  /** Draw bars and lines once, for an answer that finished while the page was open. */
  animate: boolean;
}

export const DataAnswerContext = createContext<DataAnswerState>({ drawn: [], active: new Set(), animate: false });
export const useDataAnswer = () => useContext(DataAnswerContext);
