import multiprocessing
import os
import tempfile
import unittest
import datetime
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from shared import storage
from shared.parking_service import (
    cancel_booking_atomic,
    create_booking_atomic,
    extend_booking_atomic,
    get_booking_rate,
    notify_upcoming_expiries,
    predict_facility_availability,
    release_expired_reservations,
    set_dynamic_pricing_rule,
    slot_available_for_window,
)
from shared.community_service import (
    get_facility_rating,
    get_favorites,
    set_favorite,
    submit_complaint,
    submit_review,
    update_complaint,
)
from shared.security import hash_password, verify_password
from shared import qr_service


def _process_booking(data_dir, start_event, result_queue, user_id):
    storage.DATA_DIR = data_dir
    storage._LOCKS_DIR = os.path.join(data_dir, ".locks")
    start_event.wait(10)
    result_queue.put(create_booking_atomic(user_id, user_id, 1, "2099-07-12", "09:00", "10:00"))


def _process_qr_scan(data_dir, start_event, result_queue, payload):
    storage.DATA_DIR = data_dir
    storage._LOCKS_DIR = os.path.join(data_dir, ".locks")
    start_event.wait(10)
    result_queue.put(qr_service.verify_and_process_qr(payload, action="entry", owner_id=7))


class ParkingServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.data_dir = self.temp_dir.name
        self.data_patch = mock.patch.object(storage, "DATA_DIR", self.data_dir)
        self.locks_patch = mock.patch.object(storage, "_LOCKS_DIR", os.path.join(self.data_dir, ".locks"))
        self.data_patch.start()
        self.locks_patch.start()
        self.qr_dir_patch = mock.patch.object(qr_service, "QR_DIR", os.path.join(self.data_dir, "qrcodes"))
        self.qr_dir_patch.start()
        storage.write_collection("users", [
            {"user_id": 1, "account_status": "Active"},
            {"user_id": 2, "account_status": "Active"},
        ])
        storage.write_collection("vehicles", [
            {"vehicle_id": 1, "user_id": 1, "vehicle_type": "Car"},
            {"vehicle_id": 2, "user_id": 2, "vehicle_type": "Car"},
        ])
        storage.write_collection("facilities", [{
            "facility_id": 1, "owner_id": 7, "name": "Test Lot",
            "opening_time": "06:00", "closing_time": "23:00",
        }])
        storage.write_collection("parking_slots", [{
            "slot_id": 1, "facility_id": 1, "slot_number": "A1",
            "vehicle_type": "Car", "current_status": "Available",
        }])
        storage.write_collection("bookings", [])
        storage.write_collection("sessions", [])
        storage.write_collection("rates", [{
            "facility_id": 1, "vehicle_type": "Car", "rate_per_hour": 20.0,
        }])

    def tearDown(self):
        self.qr_dir_patch.stop()
        self.locks_patch.stop()
        self.data_patch.stop()
        self.temp_dir.cleanup()

    def test_non_overlapping_reservations_share_a_slot(self):
        first = create_booking_atomic(1, 1, 1, "2099-07-12", "09:00", "10:00")
        second = create_booking_atomic(2, 2, 1, "2099-07-12", "10:00", "11:00")

        self.assertTrue(first[0], first[1])
        self.assertTrue(second[0], second[1])
        self.assertEqual(len(storage.read_collection("bookings")), 2)
        self.assertEqual(storage.read_collection("parking_slots")[0]["current_status"], "Reserved")

    def test_overlapping_threaded_attempts_allow_only_one_booking(self):
        barrier = multiprocessing.Barrier(2)

        def book(user_id):
            barrier.wait(timeout=5)
            return create_booking_atomic(user_id, user_id, 1, "2099-07-12", "09:00", "10:00")

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(book, (1, 2)))

        self.assertEqual(sum(bool(result[0]) for result in results), 1)
        self.assertEqual(len(storage.read_collection("bookings")), 1)
        self.assertTrue(any("overlapping reservation" in result[1] for result in results if not result[0]))

    def test_overlapping_process_attempts_allow_only_one_booking(self):
        context = multiprocessing.get_context("spawn")
        start_event = context.Event()
        result_queue = context.Queue()
        processes = [
            context.Process(target=_process_booking, args=(self.data_dir, start_event, result_queue, user_id))
            for user_id in (1, 2)
        ]
        for process in processes:
            process.start()
        start_event.set()
        results = [result_queue.get(timeout=20) for _ in processes]
        for process in processes:
            process.join(timeout=20)
            self.assertEqual(process.exitcode, 0)

        self.assertEqual(sum(bool(result[0]) for result in results), 1)
        self.assertEqual(len(storage.read_collection("bookings")), 1)

    def test_cancellation_keeps_slot_reserved_for_another_window(self):
        first = create_booking_atomic(1, 1, 1, "2099-07-12", "09:00", "10:00")
        second = create_booking_atomic(2, 2, 1, "2099-07-12", "10:00", "11:00")
        self.assertTrue(first[0], first[1])
        self.assertTrue(second[0], second[1])

        cancelled = cancel_booking_atomic(first[2], expected_user_id=1)

        self.assertTrue(cancelled[0], cancelled[1])
        self.assertEqual(storage.read_collection("parking_slots")[0]["current_status"], "Reserved")
        self.assertEqual(storage.read_collection("bookings")[0]["qr_status"], "Inactive")

    def test_window_availability_checks_overlap_and_operating_hours(self):
        self.assertTrue(slot_available_for_window(1, "2099-07-12", "09:00", "10:00")[0])
        self.assertFalse(slot_available_for_window(1, "2099-07-12", "05:00", "06:00")[0])
        create_booking_atomic(1, 1, 1, "2099-07-12", "09:00", "10:00")
        self.assertFalse(slot_available_for_window(1, "2099-07-12", "09:30", "10:30")[0])
        self.assertTrue(slot_available_for_window(1, "2099-07-12", "10:00", "11:00")[0])

    def test_extension_is_atomic_and_blocks_overlapping_reservation(self):
        first = create_booking_atomic(1, 1, 1, "2099-07-12", "09:00", "10:00")
        second = create_booking_atomic(2, 2, 1, "2099-07-12", "11:00", "12:00")
        self.assertTrue(first[0], first[1])
        self.assertTrue(second[0], second[1])

        blocked = extend_booking_atomic(first[2], 1, "11:30")
        allowed = extend_booking_atomic(first[2], 1, "10:30")

        self.assertFalse(blocked[0])
        self.assertTrue(allowed[0], allowed[1])
        self.assertEqual(
            next(b for b in storage.read_collection("bookings") if b["booking_id"] == first[2])["end_time"],
            "10:30",
        )

    def test_dynamic_pricing_is_saved_and_snapshotted_on_booking(self):
        set_dynamic_pricing_rule(
            7, 1, "Car", "17:00", "20:00", 1.25, ["2099-07-12"], 1.5
        )
        rate = get_booking_rate(
            storage.read_collection("rates"), storage.read_collection("pricing_rules"),
            1, "Car", "2099-07-12", "18:00",
        )
        self.assertEqual(rate, 37.5)
        booking = create_booking_atomic(1, 1, 1, "2099-07-12", "18:00", "19:00")
        self.assertTrue(booking[0], booking[1])
        self.assertEqual(storage.read_collection("bookings")[0]["rate_per_hour"], 37.5)
        with self.assertRaisesRegex(ValueError, "Peak start"):
            set_dynamic_pricing_rule(7, 1, "Car", "20:00", "17:00", 1.2, [], 1.0)

    def test_availability_prediction_uses_historical_same_weekday_windows(self):
        prediction_without_history = predict_facility_availability(
            1, "2099-07-12", "09:00", "10:00"
        )
        self.assertIsNone(prediction_without_history["estimated_available"])

        storage.write_collection("bookings", [{
            "booking_id": 1, "slot_id": 1, "booking_date": "2099-07-05",
            "start_time": "09:00", "end_time": "10:00", "booking_status": "Completed",
        }])
        prediction = predict_facility_availability(1, "2099-07-12", "09:00", "10:00")
        self.assertEqual(prediction, {"estimated_available": 0, "sample_days": 1})

    def test_upcoming_expiry_notification_is_sent_once(self):
        end_time = datetime.datetime.now() + datetime.timedelta(minutes=10)
        storage.write_collection("bookings", [{
            "booking_id": 1, "user_id": 1, "slot_id": 1,
            "booking_date": end_time.strftime("%Y-%m-%d"),
            "start_time": (end_time - datetime.timedelta(hours=1)).strftime("%H:%M"),
            "end_time": end_time.strftime("%H:%M"),
            "booking_status": "Checked-in",
        }])

        self.assertEqual(notify_upcoming_expiries(), 1)
        self.assertEqual(notify_upcoming_expiries(), 0)
        notifications = storage.read_collection("notifications")
        self.assertEqual(len(notifications), 1)
        self.assertEqual(notifications[0]["title"], "Parking Expiring Soon")

    def test_expiry_does_not_release_checked_in_vehicle(self):
        storage.write_collection("bookings", [
            {
                "booking_id": 1, "user_id": 1, "slot_id": 1, "booking_date": "2000-01-01",
                "start_time": "09:00", "end_time": "10:00", "booking_status": "Checked-in",
            },
            {
                "booking_id": 2, "user_id": 2, "slot_id": 1, "booking_date": "2000-01-01",
                "start_time": "09:00", "end_time": "10:00", "booking_status": "Confirmed",
            },
        ])
        storage.write_collection("parking_slots", [{
            "slot_id": 1, "facility_id": 1, "slot_number": "A1",
            "vehicle_type": "Car", "current_status": "Occupied",
        }])
        storage.write_collection("sessions", [{
            "session_id": 1, "booking_id": 1, "session_status": "Active",
        }])

        expired_count = release_expired_reservations()

        self.assertEqual(expired_count, 1)
        bookings = storage.read_collection("bookings")
        self.assertEqual(bookings[0]["booking_status"], "Checked-in")
        self.assertEqual(bookings[1]["booking_status"], "Expired")
        self.assertEqual(bookings[1]["qr_status"], "Inactive")
        self.assertEqual(storage.read_collection("parking_slots")[0]["current_status"], "Occupied")

    def test_favorite_and_review_services_enforce_user_and_booking_rules(self):
        set_favorite(1, 1)
        set_favorite(1, 1)
        self.assertEqual(len(get_favorites(1)), 1)
        set_favorite(1, 1, False)
        self.assertEqual(get_favorites(1), [])

        storage.write_collection("bookings", [{
            "booking_id": 1, "user_id": 1, "slot_id": 1, "booking_status": "Confirmed",
        }])
        with self.assertRaisesRegex(ValueError, "completed booking"):
            submit_review(1, 1, 5, "Great")

        storage.write_collection("bookings", [{
            "booking_id": 1, "user_id": 1, "slot_id": 1, "booking_status": "Completed",
        }])
        submit_review(1, 1, 5, "Great")
        submit_review(1, 1, 3, "Updated rating")
        self.assertEqual(get_facility_rating(1), (3.0, 1))
        with self.assertRaisesRegex(ValueError, "completed booking"):
            submit_review(2, 1, 5, "Unauthorized")
        with self.assertRaisesRegex(ValueError, "whole number"):
            submit_review(1, 1, 6, "Invalid")

    def test_complaint_submission_and_admin_response(self):
        complaint_id = submit_complaint(1, "Entry issue", "Gate did not open")
        update_complaint(complaint_id, "In Progress", "We are investigating.")
        complaint = storage.read_collection("complaints")[0]
        self.assertEqual(complaint["status"], "In Progress")
        self.assertEqual(complaint["admin_response"], "We are investigating.")
        with self.assertRaisesRegex(ValueError, "Invalid complaint status"):
            update_complaint(complaint_id, "Closed", "")
        with self.assertRaisesRegex(ValueError, "does not belong"):
            submit_complaint(1, "Wrong booking", "Details", 999)

    def test_password_hash_is_not_stored_as_plaintext_and_verifies(self):
        encoded = hash_password("test-password")
        self.assertNotEqual(encoded, "test-password")
        self.assertTrue(verify_password("test-password", encoded))
        self.assertFalse(verify_password("wrong-password", encoded))

    def test_qr_ticket_checkin_checkout_and_reuse_rejection(self):
        scheduled_start = datetime.datetime.now() + datetime.timedelta(minutes=1)
        booking_date = scheduled_start.strftime("%Y-%m-%d")
        start_time = scheduled_start.strftime("%H:%M")
        end_time = (scheduled_start + datetime.timedelta(hours=2)).strftime("%H:%M")
        created = create_booking_atomic(1, 1, 1, booking_date, start_time, end_time)
        self.assertTrue(created[0], created[1])
        legacy_token = "PARKSLOT|1|1|1|legacy-secret"
        bookings = storage.read_collection("bookings")
        bookings[0]["qr_token"] = legacy_token
        bookings[0]["qr_status"] = "Active"
        storage.write_collection("bookings", bookings)
        legacy_scan = qr_service.verify_and_process_qr(
            legacy_token, action="entry", owner_id=7
        )
        self.assertFalse(legacy_scan["ok"])
        self.assertIn("legacy QR ticket has been disabled", legacy_scan["message"])
        qr_dir = os.path.join(self.data_dir, "qrcodes")
        receipt_dir = os.path.join(self.data_dir, "receipts")
        with mock.patch.object(qr_service, "QR_DIR", qr_dir), \
             mock.patch("shared.billing_service.QR_DIR", qr_dir), \
             mock.patch("shared.billing_service.RECEIPTS_DIR", receipt_dir):
            token, path = qr_service.generate_booking_qr(created[2], 1, 1)
            self.assertTrue(os.path.exists(path))
            stored = storage.read_collection("bookings")[0]["qr_token"]
            self.assertEqual(stored, token)
            self.assertNotEqual(token, legacy_token)
            self.assertTrue(token.startswith("PARKSLOT|v1|"))
            self.assertEqual(qr_service.decode_qr_from_image(path), token)
            self.assertEqual(qr_service.generate_booking_qr(created[2], 1, 1)[0], token)

            payload = token
            old_ticket = qr_service.verify_and_process_qr(legacy_token, action="entry", owner_id=7)
            self.assertFalse(old_ticket["ok"])
            self.assertIn("token mismatch", old_ticket["message"])
            entry_time = scheduled_start + datetime.timedelta(seconds=5)
            with mock.patch.object(qr_service, "_current_datetime", return_value=entry_time):
                entry = qr_service.verify_and_process_qr(payload, action="entry", owner_id=7)
            self.assertTrue(entry["ok"], entry["message"])
            self.assertEqual(entry["action"], "entry")
            self.assertEqual(storage.read_collection("bookings")[0]["booking_status"], "Checked-in")
            self.assertTrue(storage.read_collection("sessions")[0]["actual_entry"])
            self.assertIsNone(storage.read_collection("sessions")[0]["actual_exit"])
            self.assertEqual(storage.read_collection("parking_slots")[0]["current_status"], "Occupied")
            self.assertEqual(storage.read_collection("bookings")[0]["qr_token"], token)
            self.assertEqual(storage.read_collection("bookings")[0]["qr_status"], "Active")
            self.assertTrue(os.path.exists(path))
            self.assertEqual(qr_service.generate_booking_qr(created[2], 1, 1)[0], token)

            checkout = qr_service.verify_and_process_qr(payload, action="exit", owner_id=7)
            self.assertTrue(checkout["ok"], checkout["message"])
            self.assertEqual(checkout["action"], "exit")
            self.assertEqual(storage.read_collection("bookings")[0]["booking_status"], "Completed")
            self.assertEqual(storage.read_collection("bookings")[0]["qr_status"], "Inactive")
            self.assertTrue(os.path.exists(checkout["receipt_path"]))
            self.assertTrue(os.path.exists(path))
            self.assertTrue(storage.read_collection("sessions")[0]["actual_exit"])
            self.assertEqual(storage.read_collection("sessions")[0]["session_status"], "Closed")
            self.assertEqual(storage.read_collection("parking_slots")[0]["current_status"], "Available")
            history = storage.read_collection("qr_verifications")
            self.assertEqual(
                [(item["scan_type"], item["result"]) for item in history],
                [
                    ("ENTRY", "REJECTED"), ("ENTRY", "REJECTED"),
                    ("ENTRY", "SUCCESS"), ("EXIT", "SUCCESS"),
                ],
            )
            repeated = qr_service.verify_and_process_qr(payload, action="exit")
            self.assertFalse(repeated["ok"])
            self.assertIn("already Completed", repeated["message"])
            self.assertEqual(storage.read_collection("qr_verifications")[-1]["result"], "REJECTED")
            with self.assertRaisesRegex(ValueError, "inactive"):
                qr_service.generate_booking_qr(created[2], 1, 1)

    def test_qr_entry_rejects_wrong_owner_and_out_of_window(self):
        scheduled_start = datetime.datetime.now() + datetime.timedelta(minutes=2)
        created = create_booking_atomic(
            1, 1, 1, scheduled_start.strftime("%Y-%m-%d"),
            scheduled_start.strftime("%H:%M"),
            (scheduled_start + datetime.timedelta(hours=1)).strftime("%H:%M"),
        )
        self.assertTrue(created[0], created[1])
        token, _ = qr_service.generate_booking_qr(created[2], 1, 1)

        booked_start = datetime.datetime.strptime(
            f"{scheduled_start.strftime('%Y-%m-%d')} {scheduled_start.strftime('%H:%M')}",
            "%Y-%m-%d %H:%M",
        )
        before_start = booked_start - datetime.timedelta(seconds=1)
        with mock.patch.object(qr_service, "_current_datetime", return_value=before_start):
            early = qr_service.verify_and_process_qr(token, action="entry", owner_id=7)
        self.assertFalse(early["ok"])
        self.assertIn("before the booking start", early["message"])

        with mock.patch.object(
            qr_service, "_current_datetime",
            return_value=scheduled_start + datetime.timedelta(seconds=1),
        ):
            wrong_owner = qr_service.verify_and_process_qr(token, action="entry", owner_id=99)
        self.assertFalse(wrong_owner["ok"])
        self.assertIn("different facility owner", wrong_owner["message"])

        after_deadline = scheduled_start + datetime.timedelta(minutes=31)
        with mock.patch.object(qr_service, "_current_datetime", return_value=after_deadline):
            expired = qr_service.verify_and_process_qr(token, action="entry", owner_id=7)
        self.assertFalse(expired["ok"])
        self.assertIn("entry window has expired", expired["message"])
        booking = storage.read_collection("bookings")[0]
        self.assertEqual(booking["booking_status"], "Expired")
        self.assertEqual(booking["qr_status"], "Inactive")
        with self.assertRaisesRegex(ValueError, "inactive"):
            qr_service.generate_booking_qr(created[2], 1, 1)

    def test_qr_scan_requires_token_unless_owner_uses_manual_id(self):
        scheduled_start = datetime.datetime.now() + datetime.timedelta(minutes=1)
        created = create_booking_atomic(
            1, 1, 1, scheduled_start.strftime("%Y-%m-%d"),
            scheduled_start.strftime("%H:%M"),
            (scheduled_start + datetime.timedelta(hours=1)).strftime("%H:%M"),
        )
        self.assertTrue(created[0], created[1])
        token, _ = qr_service.generate_booking_qr(created[2], 1, 1)
        rejected = qr_service.verify_and_process_qr(str(created[2]), action="entry", owner_id=7)
        self.assertFalse(rejected["ok"])
        self.assertIn("secure QR token is required", rejected["message"])

        with mock.patch.object(
            qr_service, "_current_datetime",
            return_value=scheduled_start + datetime.timedelta(seconds=5),
        ):
            accepted = qr_service.verify_and_process_qr(
                str(created[2]), action="entry", owner_id=7, allow_booking_id=True
            )
        self.assertTrue(accepted["ok"], accepted["message"])
        self.assertEqual(storage.read_collection("bookings")[0]["qr_token"], token)

    def test_concurrent_qr_entry_scans_only_check_in_once(self):
        scheduled_start = datetime.datetime.now() + datetime.timedelta(minutes=1)
        created = create_booking_atomic(
            1, 1, 1, scheduled_start.strftime("%Y-%m-%d"),
            scheduled_start.strftime("%H:%M"),
            (scheduled_start + datetime.timedelta(hours=1)).strftime("%H:%M"),
        )
        self.assertTrue(created[0], created[1])
        token, _ = qr_service.generate_booking_qr(created[2], 1, 1)
        barrier = multiprocessing.Barrier(2)

        def scan():
            barrier.wait(timeout=5)
            return qr_service.verify_and_process_qr(token, action="entry", owner_id=7)

        with mock.patch.object(
            qr_service, "_current_datetime",
            return_value=scheduled_start + datetime.timedelta(seconds=5),
        ):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda _index: scan(), range(2)))

        self.assertEqual(sum(bool(result["ok"]) for result in results), 1)
        self.assertEqual(len(storage.read_collection("sessions")), 1)
        self.assertEqual(len(storage.read_collection("qr_verifications")), 2)

    def test_concurrent_process_qr_scans_only_check_in_once(self):
        now = datetime.datetime.now()
        token = qr_service.build_qr_token()
        storage.write_collection("settings", {"booking_expiry_mins": "1440"})
        storage.write_collection("bookings", [{
            "booking_id": 1, "user_id": 1, "vehicle_id": 1, "slot_id": 1,
            "booking_date": now.strftime("%Y-%m-%d"),
            "start_time": "00:00", "end_time": "23:59",
            "booking_status": "Confirmed", "qr_status": "Active",
            "qr_token": token, "rate_per_hour": 20.0,
        }])
        context = multiprocessing.get_context("spawn")
        start_event = context.Event()
        result_queue = context.Queue()
        processes = [
            context.Process(
                target=_process_qr_scan,
                args=(self.data_dir, start_event, result_queue, token),
            )
            for _ in range(2)
        ]
        for process in processes:
            process.start()
        start_event.set()
        results = [result_queue.get(timeout=30) for _ in processes]
        for process in processes:
            process.join(timeout=30)
            self.assertEqual(process.exitcode, 0)

        self.assertEqual(sum(bool(result["ok"]) for result in results), 1)
        self.assertEqual(len(storage.read_collection("sessions")), 1)
        self.assertEqual(len(storage.read_collection("qr_verifications")), 2)

    def test_invalid_and_cancelled_qr_scans_are_rejected_and_logged(self):
        scheduled_start = datetime.datetime.now() + datetime.timedelta(minutes=1)
        created = create_booking_atomic(
            1, 1, 1, scheduled_start.strftime("%Y-%m-%d"),
            scheduled_start.strftime("%H:%M"),
            (scheduled_start + datetime.timedelta(hours=1)).strftime("%H:%M"),
        )
        self.assertTrue(created[0], created[1])
        token, _ = qr_service.generate_booking_qr(created[2], 1, 1)

        invalid = qr_service.verify_and_process_qr(
            "PARKSLOT|v1|not-a-valid-ticket", action="entry", owner_id=7
        )
        self.assertFalse(invalid["ok"])

        cancelled = cancel_booking_atomic(created[2], expected_user_id=1)
        self.assertTrue(cancelled[0], cancelled[1])
        cancelled_scan = qr_service.verify_and_process_qr(token, action="entry", owner_id=7)
        self.assertFalse(cancelled_scan["ok"])
        self.assertIn("Cancelled", cancelled_scan["message"])
        with self.assertRaisesRegex(ValueError, "inactive"):
            qr_service.generate_booking_qr(created[2], 1, 1)
        results = [item["result"] for item in storage.read_collection("qr_verifications")]
        self.assertEqual(results, ["REJECTED", "REJECTED"])

    def test_concurrent_qr_exit_scans_only_check_out_once(self):
        scheduled_start = datetime.datetime.now() + datetime.timedelta(minutes=1)
        created = create_booking_atomic(
            1, 1, 1, scheduled_start.strftime("%Y-%m-%d"),
            scheduled_start.strftime("%H:%M"),
            (scheduled_start + datetime.timedelta(hours=1)).strftime("%H:%M"),
        )
        self.assertTrue(created[0], created[1])
        token, _ = qr_service.generate_booking_qr(created[2], 1, 1)
        with mock.patch.object(
            qr_service, "_current_datetime",
            return_value=scheduled_start + datetime.timedelta(seconds=5),
        ):
            entry = qr_service.verify_and_process_qr(token, action="entry", owner_id=7)
        self.assertTrue(entry["ok"], entry["message"])

        barrier = multiprocessing.Barrier(2)

        def scan_exit():
            barrier.wait(timeout=5)
            return qr_service.verify_and_process_qr(token, action="exit", owner_id=7)

        with mock.patch("shared.billing_service.RECEIPTS_DIR", os.path.join(self.data_dir, "receipts")), \
             mock.patch("shared.billing_service.QR_DIR", os.path.join(self.data_dir, "qrcodes")):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda _index: scan_exit(), range(2)))

        self.assertEqual(sum(bool(result["ok"]) for result in results), 1)
        self.assertEqual(len(storage.read_collection("payments")), 1)
        self.assertEqual(storage.read_collection("bookings")[0]["booking_status"], "Completed")


if __name__ == "__main__":
    unittest.main()
