/* nRF5340 app core, TrustZone NON-SECURE sandbox image.
   Placed by the swarmit bootloader at flash 0x10000; RAM is the 128 KiB NS
   region. The bootloader reads word[0] (=_stack_start) as MSP and word[1] as
   the reset vector, so a bare cortex-m-rt vector table at FLASH origin is all
   the "image header" swarmit needs. */
MEMORY
{
  FLASH : ORIGIN = 0x00010000, LENGTH = 0x000F0000
  RAM   : ORIGIN = 0x20020000, LENGTH = 0x00020000
}
