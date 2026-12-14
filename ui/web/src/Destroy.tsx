import { createContext, useContext, useEffect } from "react";

// The Allow destroy switch in the header. Every button that deletes a VM
// (destroy network, destroy host, rebuild template) is disabled until it's
// on. It's off on every page load, off again once a destroy has started,
// and off after IDLE_MS without a click or a key press, so it's never left
// on and one can't be started by a stray click.

export const IDLE_MS = 10 * 60 * 1000;
export const DestroyArmed = createContext<{ armed: boolean; setArmed: (on: boolean) => void }>({
  armed: false,
  setArmed: () => {},
});

export function DestroySwitch() {
  const { armed, setArmed } = useContext(DestroyArmed);
  useEffect(() => {
    if (!armed) return;
    let last = Date.now();
    const used = () => { last = Date.now(); };
    const check = window.setInterval(() => { if (Date.now() - last > IDLE_MS) setArmed(false); }, 5000);
    window.addEventListener("pointerdown", used, true);
    window.addEventListener("keydown", used, true);
    return () => {
      window.clearInterval(check);
      window.removeEventListener("pointerdown", used, true);
      window.removeEventListener("keydown", used, true);
    };
  }, [armed, setArmed]);
  return (
    <label className={`switch${armed ? " on" : ""}`}
           title={armed ? `Destroy buttons are enabled. It turns off after ${IDLE_MS / 60000} minutes without use.`
                        : "Turn on to enable the Destroy buttons"}>
      <span>Allow destroy</span>
      <button type="button" role="switch" aria-checked={armed} onClick={() => setArmed(!armed)}>
        <span className="knob" />
      </button>
    </label>
  );
}

export const DESTROY_OFF_TITLE = "Turn on Allow destroy, top right, to enable this";
