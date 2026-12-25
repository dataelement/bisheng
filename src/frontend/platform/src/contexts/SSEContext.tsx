import { createContext, useCallback, useState } from "react";

const initialValue = {
  updateSSEData: ({}) => {},
  sseData: {},
  isBuilding: false,
  setIsBuilding: (isBuilding: boolean) => {},
};

const SSEContext = createContext(initialValue);

export function SSEProvider({ children }) {
  const [sseData, setSSEData] = useState({});
  const [isBuilding, setIsBuilding] = useState(false);

  const updateSSEData = useCallback((newData: any) => {
    setSSEData((prevData) => ({
      ...prevData,
      ...newData,
    }));
  }, []);

  return (
    <SSEContext.Provider
      value={{ sseData, updateSSEData, isBuilding, setIsBuilding }}
    >
      {children}
    </SSEContext.Provider>
  );
}
