# VPN Access Guide

**Company:** Kestrel Systems Pvt. Ltd. | **Registered Office:** 5th Floor, Orbit Tower, Baner Road, Pune - 411045, Maharashtra, India
**Version:** 1.2 | **Effective Date:** 1 June 2026 | **Next Review:** 1 June 2027 | **Owner:** IT Service Desk

**At a Glance:** Kestrel uses GlobalProtect VPN for all access to internal systems from outside the office. Connect to the gateway vpn.kestrelsystems.in and approve the sign-in on the Authenticator app. A session ends after 12 hours, and an idle session after 30 minutes. Contractors get VPN access only for the length of their contract.

## 1. Who Needs the VPN

Every employee and contractor must connect to the VPN before opening any internal system from outside a Kestrel office, including the HR portal, Jira, Confluence, the internal Git server and the shared drives. Email, Teams and the public website work without the VPN. Inside a Kestrel office, the office network already reaches internal systems, so the VPN isn't needed.

## 2. Installing and Connecting

The GlobalProtect client is installed on every company laptop before it is handed over. To connect, open GlobalProtect from the system tray, enter the portal address vpn.kestrelsystems.in, sign in with your Kestrel email and password, and approve the push notification on the Microsoft Authenticator app. The first connection on a new laptop can take up to 2 minutes while settings are downloaded. Personal laptops and phones can't connect to the VPN: only devices enrolled in device management can.

## 3. Session Limits

A VPN session ends automatically after 12 hours, and you must sign in again. A session with no traffic for 30 minutes is disconnected. Up to 2 devices per person can be connected at the same time, such as a laptop and a company phone. Split tunnelling is on, so video calls and general web browsing don't go through the VPN.

## 4. Contractors and Vendors

Contractors receive VPN access for the length of their contract, set by their Kestrel manager when the account is requested. Access ends automatically on the contract end date. A vendor who needs short-term access, such as for a support visit, gets a temporary account valid for at most 14 days, approved by the IT Security team.

## 5. Common Problems

If GlobalProtect says "Gateway not reachable", check that your internet works without the VPN first, then restart the client. If you never receive the Authenticator prompt, check that your phone has a network connection and that notifications for Authenticator are allowed. If the VPN connects but internal sites don't open, sign out and back in to refresh your access. If none of these work, raise a ticket with the IT Service Desk and include the error message shown.
