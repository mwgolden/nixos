import { createContext, useContext } from "react";

// The Allow destroy switch in the header. Every button that deletes a VM
// (destroy network, destroy host, rebuild template) is disabled until it's
// on. It's off on every page load, and off again once a destroy has started,
// so one can't be started by a stray click.
export const DestroyArmed = createContext<{ armed: boolean; setArmed: (on: boolean) => void }>({
  armed: false,
  setArmed: () => {},
});

export function DestroySwitch() {
  const { armed, setArmed } = useContext(DestroyArmed);
  return (
    <label className={`switch${armed ? " on" : ""}`}
           title={armed ? "Destroy buttons are enabled" : "Turn on to enable the Destroy buttons"}>
      <span>Allow destroy</span>
      <button type="button" role="switch" aria-checked={armed} onClick={() => setArmed(!armed)}>
        <span className="knob" />
      </button>
    </label>
  );
}

export const DESTROY_OFF_TITLE = "Turn on Allow destroy, top right, to enable this";
