"""Reviewed additions shared by draft updates and publication."""

# These are the reviewed package bytes, never SQL supplied by a project author.
# Each file creates only the named new relations and their indexes.
MODULE_PACKAGES = {
    "drizzle/0110_module_catalog.sql": (
        "4d00be7cd199f0250753d159c2679b1a6487685736554d5a70110af1a859411f",
        ("module_catalog_items",),
    ),
    "drizzle/0120_module_cart.sql": (
        "615acab20c00691db63f2692c1a7c014a867ed42b39fff5e368e4696b5fca697",
        ("module_cart_items", "module_order_items", "module_orders"),
    ),
    "drizzle/0121_module_order_cancellations.sql": (
        "f14c11ca51c9f8684abccde26ad548b1b66489bf21ea46079ab0df6d65d15690",
        ("module_order_cancellations",),
    ),
    "drizzle/0140_module_booking.sql": (
        "99f3af6d57751db662c7ba3526d55500a927c7022f51c40e27c79ee048bd3cf2",
        ("module_booking_slots", "module_bookings"),
    ),
    "drizzle/0150_module_payments.sql": (
        "c3ac45b5c05ff591bb0afc9b7a6491d51b5775e78d88fcd212c1022efb4c3da7",
        ("module_payments",),
    ),
    "drizzle/0151_module_online_payments.sql": (
        "21b38335a34f3f96b4909db604a7056c55f79b7184e2eacc1188e6edf5d2c145",
        ("module_online_payments",),
    ),
    "drizzle/0160_module_cafe_details.sql": (
        "546c5e3af09561b524dd04d6c07ec7978fe6da53dae8656b84ac64eb338cc705",
        ("module_catalog_details",),
    ),
    "drizzle/0161_module_booking_guests.sql": (
        "bd5ccb0e8c041c7b083d497506dd295bf2261ee9bb80cbf08f3af015ce5a5346",
        ("module_booking_capacity", "module_booking_parties"),
    ),
    "drizzle/0162_module_pickup_notes.sql": (
        "42fe095c621844c75ddbd37eda8a214b9c89ebf80073a84bcef93289bb811235",
        ("module_pickup_notes",),
    ),
    "drizzle/0163_module_cafe_profile.sql": (
        "9f832783d1f3fb8df030c2ed60d972a8ba8e9aa05003963fd4fcee21608e2019",
        ("module_cafe_profile",),
    ),
    "drizzle/0164_module_stock_access.sql": (
        "a84dae1d37add01affbaff6d704dbcbd32095db00cabe7c2685134f6011880d7",
        ("module_stock_access",),
    ),
    "drizzle/0165_module_forms.sql": (
        "4148e2aa19bbee59cc2c45749af0f157cc254d74b34bb97054402c205d193ebc",
        ("module_forms", "module_form_submissions", "module_form_requests"),
    ),
    "drizzle/0166_module_ai_tasks.sql": (
        "cd8a118dee6861fb7c201ce90369af2cfc6614b1d40d880fafb8a2db8c9db264",
        ("module_ai_task_settings", "module_ai_task_runs"),
    ),
    "drizzle/0167_module_resources.sql": (
        "2731101288fa8ec1b038fc26c53e89ab740693883a7c98ae1dfb2d75602abcfc",
        ("module_resources", "module_resource_reservations"),
    ),
    "drizzle/0168_module_reminders.sql": (
        "d77597019ae388bf748e408402b8c7bbb1baf77e68a38129915ef61d10303179",
        ("module_reminder_settings", "module_reminder_preferences", "module_reminder_dispatches"),
    ),
    "drizzle/0169_module_catalog_kind.sql": (
        "b1d0728ca9d63e2166a1b207dd647a0e271460971a6fabb7c89510c541ca32d3",
        ("module_catalog_kind",),
    ),
    "drizzle/0170_module_team_profiles.sql": (
        "1b8d18c937e16174d7bf3a017e717556e561b799bc55ce05b5b58a598aeb2cdc",
        ("module_team_profiles",),
    ),
    "drizzle/0171_module_booking_closures.sql": (
        "7f2332ef2f01ffc2bfaba4ede72cd995257cbc70f8834cf521628e025b841a92",
        ("module_booking_closures",),
    ),
}
