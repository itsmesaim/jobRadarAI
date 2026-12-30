/** Tells the app's other open tabs that something was saved, so they do not keep showing the
 *  old value. No data is sent: each tab asks the server again. */
const channel =
  typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel("data-changed");

export const tellOtherTabs = () => channel?.postMessage("changed");
export const onOtherTabChange = (run: () => void) => channel?.addEventListener("message", run);
