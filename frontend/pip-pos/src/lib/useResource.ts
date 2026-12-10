import { useCallback, useEffect, useRef, useState } from "react";

// A changed key or a newer request supersedes the old response.
export function useResource<T>(key: string, load: () => Promise<T>) {
  const loader = useRef(load);
  loader.current = load;
  const [state, setState] = useState<{ key: string; data?: T; error?: Error }>({
    key,
  });
  const [revision, setRevision] = useState(0);
  const reload = useCallback(() => setRevision((value) => value + 1), []);
  useEffect(() => {
    let current = true;
    setState((previous) =>
      previous.key === key ? { key, data: previous.data } : { key },
    );
    loader
      .current()
      .then((data) => {
        if (current) setState({ key, data });
      })
      .catch((error) => {
        if (current)
          setState((previous) => ({
            key,
            data: previous.key === key ? previous.data : undefined,
            error,
          }));
      });
    return () => {
      current = false;
    };
  }, [key, revision]);
  return { ...(state.key === key ? state : { key }), reload };
}
