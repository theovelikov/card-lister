import { useAppInfo } from "@/hooks/useAppInfo";
import { usePersistentState } from "@/hooks/usePersistentState";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

export function useSetupGate() {
  const { info, loaded, refresh } = useAppInfo();
  const [dismissed, setDismissed] = usePersistentState("setup-dismissed", false);
  const [shown, setShown] = useState(false);
  const navigate = useNavigate();
  const needsSetup = loaded && !info.card_db.installed;
  const showSetup = !dismissed && (needsSetup || shown);

  useEffect(() => {
    if (showSetup) setShown(true);
  }, [showSetup]);

  const close = async () => {
    setDismissed(true);
    setShown(false);
    await refresh();
  };

  const finish = async () => {
    await close();
    navigate("/");
  };

  return {
    showSetup,
    showBanner: needsSetup && dismissed,
    dismiss: () => void close(),
    resume: () => setDismissed(false),
    finish: () => void finish(),
  };
}
