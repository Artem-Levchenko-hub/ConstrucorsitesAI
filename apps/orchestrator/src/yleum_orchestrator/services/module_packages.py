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
    "drizzle/0172_module_booking_waitlist.sql": (
        "c722e9b07d69805131f5fa748aed0499ff1e945a7419b6d2a772c63de868737f",
        ("module_booking_waitlist",),
    ),
    "drizzle/0173_module_booking_offers.sql": (
        "24b7ce8a3336ffce7b34a9b8594d00ec91c63e8fff58ddd22d06cb1f65db7cef",
        ("module_booking_offers",),
    ),
    "drizzle/0174_module_booking_absences.sql": (
        "e47b5801d1d436456e45adc87fcd785075bba9f7b2405f28a168b46717e9bbd4",
        ("module_booking_absences",),
    ),
    "drizzle/0176_module_pickup_windows.sql": (
        "e0aceb93cea19ca8e7ec21338a09305dd0cc787e7fbe7ac23b3b5ef51c9ae725",
        ("module_pickup_windows",),
    ),
    "drizzle/0177_module_order_fulfillment.sql": (
        "2bfcfa7407fbc12b52aa157eb5b956eaa4e4b3b20675b86a8780fa45cd15d569",
        ("module_order_fulfillment",),
    ),
    "drizzle/0178_module_order_substitutions.sql": (
        "f8ba822b10cd8ddf36a542d3fc45e00a7f40965e65786bbd867d1e837ea48b6d",
        ("module_order_substitutions",),
    ),
    "drizzle/0179_module_pickup_policy.sql": (
        "501e519ac0b4596f24e31d0b5d8a73a04d0335da990ac2a93a23142d5b0f28c4",
        ("module_pickup_policy",),
    ),
    "drizzle/0180_module_catalog_display.sql": (
        "d22ddd341baadb81cceff50d6cfb8a2899978dc1a33877b383849755c1e39ea1",
        ("module_catalog_display",),
    ),
    "drizzle/0181_module_catalog_extras.sql": (
        "5d04d8921aab30292b25ca574ef07adf6e8e1049d0e0ff396de7c101f9af86ca",
        ("module_catalog_extras",),
    ),
    "drizzle/0183_module_team_invites.sql": (
        "e7185a713bac620046d6749bbbe00219707bc283521d772ae32452365c266c0c",
        ("module_team_invites",),
    ),
    "drizzle/0184_module_team_log.sql": (
        "6e63dcd1f831a7ed11c64aad601970fe181a51372ec9a97520e34a60c2f92676",
        ("module_team_log",),
    ),
    "drizzle/0185_module_staff_limits.sql": (
        "500aafa9f2d52347f938e3e0dbeda74666e243d14b88b6f23872a12ca9659c62",
        ("module_staff_limits",),
    ),
    "drizzle/0186_module_refunds.sql": (
        "b4e78929a1594c8ce4a07a19ad75e6d92af5e93eccaa5d3855e9e998a13804d2",
        ("module_refunds",),
    ),
    "drizzle/0187_module_resource_terms.sql": (
        "f783326aefb4c4c023340e630b58bab5c54d1b78fa429800d3149fc75a2dbd3d",
        ("module_resource_terms",),
    ),
    "drizzle/0188_module_resource_handover.sql": (
        "2d2924056d4caa07cc8cab995710ab2a04c0c3535bf6df9f4ad7f5e90bffc854",
        ("module_resource_handover",),
    ),
    "drizzle/0189_module_resource_extensions.sql": (
        "2d926929135d893cd70393a3ee5249332fe6b9a643c6553f9069e9ae143a09ac",
        ("module_resource_extensions",),
    ),
    "drizzle/0190_module_form_policy.sql": (
        "01f022c2cdd9739e666830265d2f6334751793f46b43f15a0b87925286d7e0fc",
        ("module_form_policy",),
    ),
    "drizzle/0191_module_form_drafts.sql": (
        "e31565795698c2f0e3ee04c491e2c356dfa6b849bc0deee7bf2731d78fd84c11",
        ("module_form_drafts",),
    ),
    "drizzle/0192_module_form_receipts.sql": (
        "a2c61fdbe73b61d5dae87b8636051c73e574f940d4458ffced5f0f1bd1b023df",
        ("module_form_receipts",),
    ),
    "drizzle/0193_module_request_events.sql": (
        "fa03b45209599e48aa5e686a324181e2dcac46eea013714dfdd239837bd02819",
        ("module_request_events",),
    ),
    "drizzle/0194_module_chat_policy.sql": (
        "2e69064ae5d084c43e053bf5e3d124265f32cc4f5d9a3991aa4e521f9d11818e",
        ("module_chat_policy",),
    ),
    "drizzle/0195_module_chat_turns.sql": (
        "4c323604931e3e6e91aff56dabcb9a62fe0c208e7df32492c0eff69b3ea7a95b",
        ("module_chat_turns",),
    ),
    "drizzle/0196_module_chat_usage.sql": (
        "0da1e37d8ad6b397d7c8da11b2767bd4968f62d9e11db42a03b2def9182b6a72",
        ("module_chat_usage",),
    ),
    "drizzle/0197_module_task_versions.sql": (
        "ceb74f1d001c5ed70a9320c3324e406931494b5b5e586523b905615d1038e267",
        ("module_task_versions",),
    ),
    "drizzle/0198_module_status_consent.sql": (
        "f39dc907048c1ff866f5247e7fe415cd47e8b1323d0f9e8c28c44d265d8de7e7",
        ("module_status_consent",),
    ),
    "drizzle/0199_module_status_events.sql": (
        "7269926508d1cfde74f3cd9063566958e76a74954672fd330b5b310f4b138df3",
        ("module_status_events",),
    ),
    "drizzle/0200_module_delivery_errors.sql": (
        "da40fe1c11ee24b584eea56a294684501c546fafad1f7938fb8ca45c5ee638ba",
        ("module_delivery_errors",),
    ),
    "drizzle/0201_module_customer_notes.sql": (
        "f4185c18358b785792f5ab5cb01c3726f94da655c6264a5483a418f75786a3d1",
        ("module_customer_notes",),
    ),
    "drizzle/0202_module_admin_links.sql": (
        "5ff67e26f5bdd9a6b1cf61990f8020ba9aab9870298dcdb34cb6146282e64906",
        ("module_admin_links",),
    ),
    "drizzle/0203_module_admin_revocations.sql": (
        "cfde8704116fef20e7fd904b308a393caf194ed0083028594e093e9a963874c3",
        ("module_admin_revocations",),
    ),
}
