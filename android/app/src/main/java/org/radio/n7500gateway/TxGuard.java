package org.radio.n7500gateway;

/** A monotonic lease plus an absolute TX limit, independent of network callbacks. */
final class TxGuard {
    private boolean active;
    private long leaseUntil, absoluteUntil;
    synchronized void arm(long now) {
        if(active) return;
        active=true; leaseUntil=now+1200; absoluteUntil=now+60000;
    }
    synchronized void lease(long now) {
        // A delayed network packet cannot revive an already expired lease.
        if(canSend(now)) leaseUntil=now+1200;
    }
    synchronized boolean canSend(long now) { return active && now<=leaseUntil && now<=absoluteUntil; }
    synchronized boolean expired(long now) { return active && !canSend(now); }
    synchronized void release() { active=false; }
}
