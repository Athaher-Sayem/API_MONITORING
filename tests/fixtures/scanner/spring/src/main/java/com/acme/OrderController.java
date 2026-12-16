package com.acme;

@RestController
@RequestMapping("/api/orders")
public class OrderController {
    @GetMapping
    public List<Order> list() { return List.of(); }

    @GetMapping("/{id}")
    public Order get(@PathVariable Long id) { return null; }

    @PostMapping
    public Order create() { return null; }

    @DeleteMapping("/{id}")
    public void delete(@PathVariable Long id) {}
}
