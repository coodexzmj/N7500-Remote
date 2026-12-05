package org.radio.n7500gateway;

public class TxGuardChecks {
    private static void check(boolean condition,String message) { if(!condition) throw new AssertionError(message); }
    public static void main(String[] args) {
        TxGuard guard=new TxGuard();
        check(!guard.canSend(0),"must start disarmed");
        guard.lease(0); check(!guard.canSend(0),"lease cannot arm");
        guard.arm(100); check(guard.canSend(100),"arm grants initial lease");
        check(guard.canSend(1300),"inclusive boundary");
        check(guard.expired(1301),"lease expires after 1200ms");
        guard.lease(1400); check(!guard.canSend(1400),"late lease cannot revive TX");
        guard.release();guard.arm(2000);
        for(long t=2300;t<62000;t+=300)guard.lease(t);
        check(guard.canSend(62000),"lease survives normal renewal");
        guard.arm(62000);guard.lease(62001);
        check(guard.expired(62001),"repeated arm must not extend 60s hard limit");
        guard.release();check(!guard.expired(999999),"release clears armed state");
        guard.arm(999999);check(guard.canSend(999999),"new PTT works after release");
        guard.release();check(!guard.canSend(1000000),"release blocks buffered audio");
        System.out.println("PASS: 11 Android TX lease / timeout / stale audio assertions");
    }
}
